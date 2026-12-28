import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.audit import AuditLog
from app.models.enums import FileFormat, UserRole
from app.models.etl_process import EtlProcessJob
from app.models.user import User
from tests.test_workflows import login

ILPD_CSV = Path(__file__).parent / "fixtures" / "ilpd.csv"
ILPD_CHECKSUM = "84feac16488de5cf89bd22bd802c77f25841fe93e9ddd32355683e94d46c3425"
ILPD_PROCESSED_CHECKSUM = "e4317a34802fb5b239f65ff7641c0bef88b119f7f61a3c6e80a8394e7eea7115"


def _create_contributor(db: Session, email: str) -> User:
    user = User(
        email=email,
        full_name=email.split("@")[0].replace(".", " ").title(),
        hashed_password=hash_password("Abc123"),
        role=UserRole.CONTRIBUTOR,
        organisation="Synthetic Test Organisation",
        title="Researcher",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_etl_process_preserves_data_and_reuses_artifact_for_publish(
    client: TestClient,
    db_session: Session,
) -> None:
    _create_contributor(db_session, "etl.process@example.org")
    headers = login(client, "etl.process@example.org")
    content = b"participant_id,age_years,outcome\nP1,34,0\nP2,41,1\n"

    created = client.post(
        "/api/v1/etl-process/jobs",
        headers=headers,
        files={"file": ("cohort.csv", content, "text/csv")},
        data={"title": "Clean cohort"},
    )
    assert created.status_code == 201, created.text
    job = created.json()
    job_id = job["id"]
    assert job["status"] == "Completed"
    assert job["progress"] == 100
    assert job["rowsIn"] == 2 and job["rowsOut"] == 2
    assert job["columnsIn"] == 3 and job["columnsOut"] == 3
    assert job["availableFormats"] == ["CSV"]
    assert job["etlQualityReport"]["verificationPassed"] is True
    assert job["summary"]["preservation"]["rowsPreserved"] is True
    assert job["summary"]["preservation"]["columnsPreserved"] is True
    assert job["summary"]["preservation"]["unexpectedDropDetected"] is False

    listed = client.get("/api/v1/etl-process/jobs", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == job_id

    detail = client.get(f"/api/v1/etl-process/jobs/{job_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["id"] == job_id
    assert len(detail.json()["logs"]) >= 5

    preview = client.get(f"/api/v1/etl-process/jobs/{job_id}/preview?limit=5", headers=headers)
    assert preview.status_code == 200
    assert preview.json()["columns"] == ["participant_id", "age_years", "outcome"]
    assert preview.json()["rows"] == [
        {"participant_id": "P1", "age_years": "34", "outcome": "0"},
        {"participant_id": "P2", "age_years": "41", "outcome": "1"},
    ]

    report = client.get(f"/api/v1/etl-process/jobs/{job_id}/report", headers=headers)
    assert report.status_code == 200
    assert report.json()["jobId"] == job_id
    assert report.json()["etlQualityReport"]["verificationPassed"] is True

    download = client.get(f"/api/v1/etl-process/jobs/{job_id}/download", headers=headers)
    assert download.status_code == 200
    assert download.content.splitlines() == [
        b"participant_id,age_years,outcome",
        b"P1,34,0",
        b"P2,41,1",
    ]
    import hashlib

    assert hashlib.sha256(download.content).hexdigest() == job["processedChecksumSha256"]
    processed_checksum = job["processedChecksumSha256"]

    metadata = {
        "title": "Published cohort",
        "description": "",
        "domain": "Women's health",
        "access": "Controlled",
    }
    published = client.post(
        f"/api/v1/etl-process/jobs/{job_id}/publish",
        headers=headers,
        json=metadata,
    )
    assert published.status_code == 201, published.text
    dataset = published.json()["dataset"]
    assert dataset["status"] == "Pending review"
    assert dataset["records"] == 2
    assert dataset["columns"] == 3
    assert dataset["provenance"]["ingestionPath"] == "etl-process"

    repository_download = client.get(f"/api/v1/datasets/{dataset['id']}/download", headers=headers)
    assert repository_download.status_code == 200
    assert repository_download.content.splitlines() == download.content.splitlines()

    refreshed = client.get(f"/api/v1/etl-process/jobs/{job_id}", headers=headers)
    assert refreshed.json()["repositoryDatasetId"] == dataset["id"]
    assert refreshed.json()["processedChecksumSha256"] == processed_checksum
    duplicate_publish = client.post(
        f"/api/v1/etl-process/jobs/{job_id}/publish",
        headers=headers,
        json=metadata,
    )
    assert duplicate_publish.status_code == 409


def test_etl_process_history_is_user_scoped_and_supports_filters(
    client: TestClient,
    db_session: Session,
) -> None:
    _create_contributor(db_session, "etl.owner@example.org")
    _create_contributor(db_session, "etl.other@example.org")
    owner_headers = login(client, "etl.owner@example.org")
    other_headers = login(client, "etl.other@example.org")

    first = client.post(
        "/api/v1/etl-process/jobs",
        headers=owner_headers,
        files={"file": ("first.csv", b"age,label\n34,0\n", "text/csv")},
        data={"title": "Alpha cohort"},
    )
    assert first.status_code == 201, first.text
    second = client.post(
        "/api/v1/etl-process/jobs",
        headers=owner_headers,
        files={"file": ("second.csv", b"age,label\n41,1\n", "text/csv")},
        data={"title": "Beta cohort"},
    )
    assert second.status_code == 201, second.text

    other_list = client.get("/api/v1/etl-process/jobs", headers=other_headers)
    assert other_list.status_code == 200
    assert other_list.json()["total"] == 0
    forbidden = client.get(
        f"/api/v1/etl-process/jobs/{first.json()['id']}",
        headers=other_headers,
    )
    assert forbidden.status_code == 403

    search = client.get("/api/v1/etl-process/jobs?search=Alpha&status=Completed", headers=owner_headers)
    assert search.status_code == 200
    assert search.json()["total"] == 1
    assert search.json()["items"][0]["title"] == "Alpha cohort"

    paged = client.get("/api/v1/etl-process/jobs?page=2&pageSize=1&sort=title", headers=owner_headers)
    assert paged.status_code == 200
    assert paged.json()["total"] == 2
    assert paged.json()["items"][0]["title"] == "Beta cohort"


def test_etl_process_rejects_unsupported_format(client: TestClient, db_session: Session) -> None:
    _create_contributor(db_session, "etl.format@example.org")
    headers = login(client, "etl.format@example.org")
    response = client.post(
        "/api/v1/etl-process/jobs",
        headers=headers,
        files={"file": ("cohort.parquet", b"not parquet", "application/octet-stream")},
        data={},
    )
    assert response.status_code == 422, response.text


def test_pipeline_reports_real_progress_and_verifies_persisted_rows(tmp_path) -> None:
    from app.core.config import Settings
    from app.etl.pipeline import run_pipeline
    from app.models.enums import FileFormat
    from app.services.storage_service import StorageService

    raw_path = tmp_path / "large-ish.csv"
    rows = ["participant_id,age_years,outcome"]
    rows.extend(f"P{index},{20 + index % 60},{index % 2}" for index in range(600))
    raw_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    milestones: list[tuple[str, int]] = []
    result = run_pipeline(
        raw_path=raw_path,
        file_format=FileFormat.CSV,
        approved_mapping={},
        storage=StorageService(Settings()),
        dataset_id="progress-dataset",
        version_id="progress-version",
        source_checksum="checksum",
        progress_callback=lambda stage, progress, _message: milestones.append((stage, progress)),
    )
    assert [progress for _, progress in milestones] == sorted(progress for _, progress in milestones)
    assert {"extract", "transform", "load", "verify"}.issubset({stage for stage, _ in milestones})
    assert result.transformation_log["load_verification"]["passed"] is True
    assert result.transformation_log["rows_out"] == 600


def test_etl_process_reports_progress_details_and_latest_job(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.etl.progress import STAGE_KEYS

    _create_contributor(db_session, "etl.progress@example.org")
    _create_contributor(db_session, "etl.progress.other@example.org")
    headers = login(client, "etl.progress@example.org")
    other_headers = login(client, "etl.progress.other@example.org")

    empty = client.get("/api/v1/etl-process/jobs/latest", headers=headers)
    assert empty.status_code == 200
    assert empty.json() is None

    created = client.post(
        "/api/v1/etl-process/jobs",
        headers=headers,
        files={"file": ("cohort.csv", b"participant_id,age_years,outcome\nP1,34,0\nP2,41,1\n", "text/csv")},
        data={"title": "Progress cohort"},
    )
    assert created.status_code == 201, created.text
    job = created.json()
    details = job["progressDetails"]

    assert job["status"] == "Completed"
    assert job["progress"] == 100
    assert job["progressStageKey"] == "completing"
    assert job["progressStageLabel"] == "Completing the ETL job"
    assert job["progressStageStatus"] == "Completed"
    assert job["progressLastUpdatedAt"]
    assert job["activityState"] == "completed"
    assert job["workerAlive"] is None
    assert details["overallProgress"] == 100
    assert details["elapsedSeconds"] >= 0
    assert [stage["key"] for stage in details["stages"]] == list(STAGE_KEYS)
    assert all(stage["status"] == "Completed" for stage in details["stages"])

    latest = client.get("/api/v1/etl-process/jobs/latest", headers=headers)
    assert latest.status_code == 200
    assert latest.json()["id"] == job["id"]
    assert client.get("/api/v1/etl-process/jobs/latest", headers=other_headers).json() is None


def _etl_process_audit_actions(db: Session, job_id: str) -> list[str]:
    return list(
        db.scalars(
            select(AuditLog.action)
            .where(AuditLog.resource_id == job_id)
            .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        ).all()
    )


def _post_ilpd(client: TestClient, headers: dict[str, str], content: bytes):
    return client.post(
        "/api/v1/etl-process/jobs",
        headers=headers,
        files={"file": ("Indian Liver Patient Dataset (ILPD).csv", content, "text/csv")},
        data={"title": "Indian Liver Patient Dataset (ILPD)"},
    )


def test_etl_process_ilpd_headerless_csv_is_processed_without_modifying_original(
    client: TestClient,
    db_session: Session,
    app,
) -> None:
    from app.services.storage_service import StorageService

    _create_contributor(db_session, "etl.ilpd@example.org")
    headers = login(client, "etl.ilpd@example.org")
    content = ILPD_CSV.read_bytes()
    assert len(content) == 23755
    assert hashlib.sha256(content).hexdigest() == ILPD_CHECKSUM

    created = _post_ilpd(client, headers, content)
    assert created.status_code == 201, created.text
    job = created.json()
    job_id = job["id"]

    assert job["status"] == "Completed"
    assert job["errorMessage"] is None
    assert job["progress"] == 100
    assert job["progressStageKey"] == "completing"
    assert job["progressStageStatus"] == "Completed"
    assert job["progressLastUpdatedAt"]
    assert job["activityState"] == "completed"
    assert job["rowsIn"] == 582 and job["rowsOut"] == 578
    assert job["columnsIn"] == 11 and job["columnsOut"] == 11
    assert job["checksumSha256"] == ILPD_CHECKSUM
    assert job["processedChecksumSha256"] == ILPD_PROCESSED_CHECKSUM
    assert job["etlQualityReport"]["verificationPassed"] is True

    summary = job["summary"]
    assert summary["missing_value_analysis"]["strategy"] == "majority_cleanup"
    assert summary["missing_value_analysis"]["totalMissingValues"] == 4
    assert summary["preservation"]["rowsRemovedByMissingValues"] == 4
    assert summary["preservation"]["columnsPreserved"] is True
    assert summary["preservation"]["duplicatesDetected"] == 13
    assert summary["preservation"]["duplicatesRemoved"] == 0
    assert summary["load_verification"]["passed"] is True
    assert summary["load_verification"]["originalChecksumSha256"] == ILPD_CHECKSUM
    assert summary["load_verification"]["processedChecksumSha256"] == ILPD_PROCESSED_CHECKSUM
    assert summary["validation_summary"]["errorFindings"] == 0
    assert summary["validation_summary"]["warningFindings"] == 0
    assert all(entry["level"] != "ERROR" for entry in job["logs"])

    record = db_session.get(EtlProcessJob, job_id)
    storage = StorageService(app.state.settings)
    raw_path = storage.resolve(record.raw_file_path, kind="raw")
    processed_path = storage.resolve(record.processed_file_path, kind="processed")
    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == ILPD_CHECKSUM
    assert hashlib.sha256(processed_path.read_bytes()).hexdigest() == ILPD_PROCESSED_CHECKSUM
    assert len(processed_path.read_text(encoding="utf-8").splitlines()) == 579

    download = client.get(f"/api/v1/etl-process/jobs/{job_id}/download", headers=headers)
    assert download.status_code == 200
    assert hashlib.sha256(download.content).hexdigest() == ILPD_PROCESSED_CHECKSUM

    preview = client.get(f"/api/v1/etl-process/jobs/{job_id}/preview?limit=3", headers=headers)
    assert preview.status_code == 200
    assert preview.json()["rowCount"] == 578 and preview.json()["columnCount"] == 11
    assert preview.json()["columns"] == ["65", "Female", "0.7", "0.1", "187", "16", "18", "6.8", "3.3", "0.9", "1"]

    assert _etl_process_audit_actions(db_session, job_id) == [
        "etl_process.created",
        "etl_process.completed",
    ]
    listed = client.get("/api/v1/etl-process/jobs", headers=headers)
    assert listed.status_code == 200 and listed.json()["total"] == 1
    assert client.get("/api/v1/etl-process/jobs/latest", headers=headers).json()["id"] == job_id


def test_etl_process_ilpd_retry_after_commit_failure_has_no_duplicate_outputs_or_audit(
    client: TestClient,
    db_session: Session,
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _create_contributor(db_session, "etl.ilpd.retry@example.org")
    headers = login(client, "etl.ilpd.retry@example.org")
    content = ILPD_CSV.read_bytes()
    processed_root = Path(app.state.settings.processed_storage_dir)

    real_commit = db_session.commit
    calls = {"count": 0}

    def fail_first_commit() -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            raise OperationalError(
                "INSERT INTO etl_process_jobs",
                {},
                Exception("table etl_process_jobs has no column named progress_stage_key"),
            )
        real_commit()

    monkeypatch.setattr(db_session, "commit", fail_first_commit)
    with pytest.raises(OperationalError):
        _post_ilpd(client, headers, content)
    db_session.rollback()

    assert calls["count"] == 1
    assert db_session.scalar(select(func.count()).select_from(EtlProcessJob)) == 0
    assert list(db_session.scalars(select(AuditLog.action).where(AuditLog.action.like("etl_process.%")))) == []
    assert not list(processed_root.rglob("*processed.csv"))

    monkeypatch.setattr(db_session, "commit", real_commit)
    retried = _post_ilpd(client, headers, content)
    assert retried.status_code == 201, retried.text
    job = retried.json()
    assert job["status"] == "Completed"
    assert job["checksumSha256"] == ILPD_CHECKSUM
    assert job["processedChecksumSha256"] == ILPD_PROCESSED_CHECKSUM
    assert job["rowsIn"] == 582 and job["rowsOut"] == 578

    assert db_session.scalar(select(func.count()).select_from(EtlProcessJob)) == 1
    assert _etl_process_audit_actions(db_session, job["id"]) == [
        "etl_process.created",
        "etl_process.completed",
    ]
    assert len(list(processed_root.rglob("*processed.csv"))) == 1
    assert len(list(processed_root.rglob("*transform-log.json"))) == 1


def test_etl_process_activity_handles_datetime_progress_timestamps(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.services import etl_process_service

    user = _create_contributor(db_session, "etl.activity@example.org")
    now_utc = datetime.now(UTC)
    assert etl_process_service._parse_iso("2026-12-28T06:46:55+00:00") == datetime(
        2026, 12, 28, 6, 46, 55, tzinfo=UTC
    )
    assert etl_process_service._parse_iso(now_utc.replace(tzinfo=None)) == now_utc
    assert etl_process_service._parse_iso(None) is None

    job = EtlProcessJob(
        id="activity-job",
        owner_id=user.id,
        title="Processing ILPD",
        original_filename="ilpd.csv",
        file_format=FileFormat.CSV,
        checksum_sha256=ILPD_CHECKSUM,
        file_size_bytes=23755,
        raw_file_path="raw/activity-job.csv",
        status="Processing",
        current_stage="uploading",
    )
    # SQLite DateTime(timezone=True) values are returned as naive Python datetimes.
    job.progress_last_updated_at = now_utc.replace(tzinfo=None)
    state, _message, _alive = etl_process_service._activity(job)
    assert state == "active"

    job.progress_last_updated_at = None
    job.started_at = (now_utc - timedelta(minutes=5)).replace(tzinfo=None)
    state, message, _alive = etl_process_service._activity(job)
    assert state == "stalled"
    assert "No ETL progress update for" in message

