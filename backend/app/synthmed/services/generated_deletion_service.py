from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.user import User
from app.services.audit_service import log_audit
from app.synthmed.services.generation_service import _generated_artifact_matches, job_for_generated
from app.synthmed.services.source_service import ensure_generated_access, get_generated
from app.synthmed.services.storage_service import SynthMedStorageService


def _active_artifact_paths(db: Session, generated: Any) -> list[str]:
    candidates = [generated.stored_path]
    job = job_for_generated(db, generated.id)
    if job is not None:
        paths = (job.config_json or {}).get("generatedPaths") or {}
        if isinstance(paths, dict):
            candidates.extend(str(value) for value in paths.values())
    result: list[str] = []
    for candidate in candidates:
        if not candidate or candidate in result:
            continue
        parts = Path(candidate).parts
        if "versions" in parts or not _generated_artifact_matches(candidate, generated.id):
            continue
        result.append(candidate)
    return result


def delete_generated_dataset(
    db: Session,
    *,
    generated_id: str,
    user: User,
    settings: Settings,
    confirmation: str,
    request: Request | None = None,
) -> dict[str, Any]:
    generated = get_generated(db, generated_id)
    ensure_generated_access(generated, user)
    if generated.status == "Deleted":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Generated dataset has already been deleted."
        )
    if confirmation != "delete":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Confirmation must be the exact lowercase word 'delete'.",
        )

    storage = SynthMedStorageService(settings)
    files: list[Path] = []
    for relative in _active_artifact_paths(db, generated):
        try:
            files.append(storage.resolve_generated(relative))
        except (ValueError, FileNotFoundError):
            continue
    if not files:
        generated.status = "Deleted"
        log_audit(
            db,
            action="synthmed.generated_deleted",
            resource_type="synthmed_generated_dataset",
            resource_id=generated.id,
            actor_id=user.id,
            details={"generatedDatasetId": generated.id, "artifactCount": 0, "alreadyMissing": True},
            request=request,
        )
        db.commit()
        return {
            "generatedDatasetId": generated.id,
            "deletedFiles": 0,
            "message": "Generated dataset marked deleted; its file was already missing.",
        }

    generated.status = "Deleted"
    log_audit(
        db,
        action="synthmed.generated_deleted",
        resource_type="synthmed_generated_dataset",
        resource_id=generated.id,
        actor_id=user.id,
        details={
            "generatedDatasetId": generated.id,
            "format": generated.file_format,
            "recordCount": generated.record_count,
            "artifactCount": len(files),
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
                detail=f"Generated file could not be deleted: {error}",
            ) from error
    db.commit()
    return {
        "generatedDatasetId": generated.id,
        "deletedFiles": removed,
        "message": "Generated dataset deleted. Generation history and reports were retained.",
    }
