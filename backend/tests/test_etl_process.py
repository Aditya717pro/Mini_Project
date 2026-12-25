from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.enums import UserRole
from app.models.user import User
from tests.test_workflows import login


def _create_contributor(db: Session, email: str) -> User:
    user = User(
        email=email,
        full_name=email.split("@")[0].replace(".", " ").title(),
        hashed_password=hash_password("correct-horse-1"),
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

