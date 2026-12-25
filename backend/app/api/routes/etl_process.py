from __future__ import annotations

import json
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.api.deps import CurrentUser, get_app_settings
from app.core.config import Settings
from app.db.session import SessionLocal, get_db
from app.schemas.dataset import DatasetMetadataInput, UploadResponse
from app.schemas.etl_process import (
    EtlProcessJobResponse,
    EtlProcessListResponse,
    EtlProcessOptionsInput,
    EtlProcessPreviewResponse,
    EtlProcessReportResponse,
)
from app.services import etl_process_service

router = APIRouter(prefix="/etl-process", tags=["etl-process"])


def _session_factory(request: Request):
    return getattr(request.app.state, "test_session_factory", SessionLocal)


@router.post("/jobs", response_model=EtlProcessJobResponse, status_code=status.HTTP_201_CREATED)
async def create_etl_process_job(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> EtlProcessJobResponse:
    max_bytes = settings.max_upload_bytes
    try:
        form = await request.form(max_part_size=max_bytes + 2 * 1024 * 1024, max_files=2, max_fields=10)
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Upload could not be parsed. Ensure the file is within the {max_bytes // (1024 * 1024)} MB limit.",
        ) from error
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Select a dataset file")
        title = form.get("title")
        options = form.get("options")
        try:
            parsed_options = (
                EtlProcessOptionsInput.model_validate_json(options)
                if isinstance(options, str) and options
                else EtlProcessOptionsInput()
            )
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid ETL options: {error}",
            ) from error
        content = await file.read()
        if not content:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The uploaded file is empty")
        if len(content) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"File exceeds the {max_bytes // (1024 * 1024)} MB limit",
            )
        filename = file.filename or "upload"
        title_value = title if isinstance(title, str) else None
    finally:
        await form.close()
    job = etl_process_service.create_job(
        db,
        settings=settings,
        user=user,
        filename=filename,
        content=content,
        title=title_value,
        options=parsed_options,
        request=request,
        session_factory=_session_factory(request),
    )
    return etl_process_service.get_job_detail(db, job.id, user)


@router.get("/jobs", response_model=EtlProcessListResponse)
def list_etl_process_jobs(
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    search: str = "",
    job_status: Annotated[Literal["Processing", "Completed", "Failed"] | None, Query(alias="status")] = None,
    sort: Literal["newest", "oldest", "title", "rows"] = "newest",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50, alias="pageSize"),
) -> EtlProcessListResponse:
    return etl_process_service.list_jobs(
        db,
        user=user,
        search=search,
        status_filter=job_status,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.get("/jobs/latest", response_model=EtlProcessJobResponse | None)
def get_latest_etl_process_job(
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlProcessJobResponse | None:
    return etl_process_service.get_latest_job(db, user)


@router.get("/jobs/{job_id}", response_model=EtlProcessJobResponse)
def get_etl_process_job(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlProcessJobResponse:
    return etl_process_service.get_job_detail(db, job_id, user)


@router.get("/jobs/{job_id}/preview", response_model=EtlProcessPreviewResponse)
def preview_etl_process_job(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
    limit: int = Query(default=10, ge=1, le=100),
) -> EtlProcessPreviewResponse:
    return etl_process_service.get_preview(db, settings, job_id, user, limit=limit)


@router.get("/jobs/{job_id}/download")
def download_etl_process_job(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
):
    content, filename, media_type = etl_process_service.get_download(db, settings, job_id, user)
    quoted = quote(filename, safe="")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.get("/jobs/{job_id}/report", response_model=EtlProcessReportResponse)
def get_etl_process_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlProcessReportResponse:
    return etl_process_service.get_report(db, job_id, user)


@router.get("/jobs/{job_id}/report/download")
def download_etl_process_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
):
    report = etl_process_service.get_report(db, job_id, user)
    filename = f"etl_report_{job_id[:8]}.json"
    return Response(
        content=json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/jobs/{job_id}/publish", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
def publish_etl_process_job(
    job_id: str,
    metadata: DatasetMetadataInput,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> UploadResponse:
    return etl_process_service.publish_to_repository(
        db,
        settings=settings,
        user=user,
        job_id=job_id,
        metadata=metadata,
        request=request,
    )
