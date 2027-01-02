import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import AccessRequest, AuditLog, Dataset, DatasetMetadata, DatasetVersion, ETLJob, User
from app.models.enums import DatasetStatus, JobStatus, UserRole
from app.services.storage_service import StorageService


def create_user(db: Session, email: str, role: UserRole) -> User:
    user = User(
        email=email,
        full_name=email.split("@")[0].replace(".", " ").title(),
        hashed_password=hash_password("Abc123"),
        role=role,
        organisation="Synthetic Test Organisation",
        title="Test User",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def login(client: TestClient, email: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "Abc123"},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def upload_test_dataset(
    client: TestClient,
    headers: dict[str, str],
    *,
    description: str | None = None,
) -> str:
    metadata = {
        "title": f"Deletion test cohort {uuid4().hex[:8]}",
        "domain": "Women's health",
        "access": "Controlled",
        "age_range": "18-65 years",
        "research_task": "General clinical research",
    }
    if description is not None:
        metadata["description"] = description
    response = client.post(
        "/api/v1/datasets/",
        headers=headers,
        files={"file": ("deletion-test.csv", b"age,outcome\n34,0\n41,1\n", "text/csv")},
        data={"metadata": json.dumps(metadata)},
    )
    assert response.status_code == 201, response.text
    return response.json()["dataset"]["id"]


def delete_test_dataset(
    client: TestClient,
    url: str,
    headers: dict[str, str],
    confirmation: str = "delete",
):
    return client.request("DELETE", url, headers=headers, json={"confirmation": confirmation})


def test_register_login_and_me(client: TestClient, db_session: Session) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "new.user@example.org",
            "password": "Abc123",
            "full_name": "New User",
            "organisation": "Example Org",
            "title": "Researcher",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["role"] == "Contributor"

    headers = login(client, "new.user@example.org")
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "new.user@example.org"


def test_upload_etl_and_access_flow(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
) -> None:
    contributor = create_user(db_session, "contributor@example.org", UserRole.CONTRIBUTOR)
    researcher = create_user(db_session, "researcher@example.org", UserRole.RESEARCHER)
    create_user(db_session, "admin@example.org", UserRole.ADMINISTRATOR)
    contributor_headers = login(client, contributor.email)
    researcher_headers = login(client, researcher.email)
    admin_headers = login(client, "admin@example.org")

    csv_content = (
        "participant_id,age,sex,region,visit_date,outcome,weight_kg,notes\n"
        "P001,34,Female,England,2025-01-01,0,61.2,ok\n"
        "P002,29,Female,England,2025-01-02,1,58.0,follow-up\n"
        "P003,,Male,Scotland,2025-01-03,0,70.5,missing age\n"
        "P004,41,Male,Wales,not-a-date,1,82.1,date issue\n"
        "P005,34,Female,England,2025-01-01,0,61.2,ok\n"
    )
    metadata = {
        "title": "Synthetic Women's Health Cohort",
        "description": "Synthetic test dataset with no real patient data.",
        "domain": "Women's health",
        "access": "Controlled",
        "tags": ["synthetic", "test"],
        "age_range": "18-45 years",
        "study_design": "Retrospective cohort",
        "license": "Synthetic research use only",
        "ethics_approved": True,
        "data_dictionary_available": True,
        "intended_tasks": ["Readmission risk modelling"],
        "label_column": "outcome",
        "research_task": "Readmission risk modelling",
    }
    upload = client.post(
        "/api/v1/datasets/",
        headers=contributor_headers,
        files={"file": ("synthetic.csv", csv_content.encode(), "text/csv")},
        data={"metadata": json.dumps(metadata)},
    )
    assert upload.status_code == 201, upload.text
    payload = upload.json()
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    assert payload["dataset"]["status"] == "Processing"

    job = client.get(f"/api/v1/etl/jobs/{job_id}", headers=contributor_headers)
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "Queued"
    assert all(item["decision"] is None for item in job.json()["mappings"])

    version = db_session.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id))
    assert version is not None
    original_raw_path = version.raw_file_path
    outside = tmp_path / "poisoned.csv"
    outside.write_text("secret,not,a,dataset\n", encoding="utf-8")
    version.raw_file_path = str(outside)
    db_session.commit()
    poisoned_profile = client.post(f"/api/v1/etl/jobs/{job_id}/profile", headers=contributor_headers)
    assert poisoned_profile.status_code == 404
    assert b"secret" not in poisoned_profile.content
    version.raw_file_path = original_raw_path
    job_record = db_session.get(ETLJob, job_id)
    assert job_record is not None
    job_record.status = JobStatus.QUEUED
    job_record.current_stage = "extract"
    job_record.progress = 10
    job_record.error_message = None
    dataset_record = db_session.get(Dataset, dataset_id)
    assert dataset_record is not None
    dataset_record.status = DatasetStatus.PROCESSING
    db_session.commit()

    blocked = client.post(
        f"/api/v1/etl/jobs/{job_id}/run",
        headers=contributor_headers,
        json={"task": "Readmission risk modelling"},
    )
    assert blocked.status_code == 409

    profiled = client.post(f"/api/v1/etl/jobs/{job_id}/profile", headers=contributor_headers)
    assert profiled.status_code == 200, profiled.text
    assert profiled.json()["status"] == "Approved"
    assert profiled.json()["progress"] == 30
    assert profiled.json()["profile"]["row_count"] == 5
    assert profiled.json()["profile"]["preservation"]["columnsPreserved"] is True
    assert "visit_date" not in profiled.json()["profile"]["medicalFilter"]["excludedColumnNames"]
    assert all(item["decision"] in {"Approved", "Unmapped"} for item in profiled.json()["mappings"])

    run = client.post(
        f"/api/v1/etl/jobs/{job_id}/run",
        headers=contributor_headers,
        json={"task": "Readmission risk modelling"},
    )
    assert run.status_code == 200, run.text
    finished_job = client.get(f"/api/v1/etl/jobs/{job_id}", headers=contributor_headers)
    assert finished_job.json()["status"] == "Completed"
    summary = finished_job.json()["transformationSummary"]
    assert isinstance(summary.get("preservation"), dict)
    assert finished_job.json().get("etlQualityReport")

    detail = client.get(f"/api/v1/datasets/{dataset_id}", headers=contributor_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "Pending review"

    denied = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=researcher_headers)
    assert denied.status_code == 403

    approve = client.post(
        f"/api/v1/datasets/{dataset_id}/approve",
        headers=admin_headers,
        json={"reason": "Synthetic metadata and reports reviewed."},
    )
    assert approve.status_code == 200, approve.text
    assert approve.json()["status"] == "Available"

    visibility = client.patch(
        f"/api/v1/datasets/{dataset_id}/visibility",
        headers=contributor_headers,
        json={"visibility": "public"},
    )
    assert visibility.status_code == 200, visibility.text
    assert visibility.json()["visibility"] == "public"

    access = client.post(
        f"/api/v1/datasets/{dataset_id}/access-requests",
        headers=researcher_headers,
        json={
            "projectTitle": "Synthetic access test",
            "purpose": "Testing the governed access workflow without real patient data.",
        },
    )
    assert access.status_code == 201, access.text
    request_id = access.json()["id"]

    decision = client.patch(
        f"/api/v1/access-requests/{request_id}",
        headers=contributor_headers,
        json={"status": "Approved", "note": "Approved for synthetic testing only."},
    )
    assert decision.status_code == 200, decision.text
    assert decision.json()["status"] == "Approved"

    download = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=researcher_headers)
    assert download.status_code == 200
    assert download.content

    version = db_session.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id))
    assert version is not None
    storage = StorageService(client.app.state.settings)
    raw = storage.resolve(version.raw_file_path, kind="raw")
    processed = storage.resolve(version.processed_file_path or "", kind="processed")
    assert raw.exists() and raw.read_bytes().startswith(b"participant_id,")
    assert processed.exists()
    processed_text = processed.read_text(encoding="utf-8")
    assert "original__7__notes" not in processed_text
    assert "participant_id,age,sex,region,visit_date,outcome,weight_kg,notes" in processed_text
    majority = finished_job.json()["etlQualityReport"].get("majorityCleanup") or {}
    assert majority.get("rowsRemoved") == 2
    assert len(processed_text.splitlines()) == 4
    assert "P005,34,Female,England,2025-01-01,0,61.2,ok" in processed_text

    outside = tmp_path / "outside.csv"
    outside.write_text("secret,not,a,dataset\n", encoding="utf-8")
    version.processed_file_path = None
    version.raw_file_path = str(outside)
    db_session.commit()
    rejected = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=contributor_headers)
    assert rejected.status_code == 404
    assert b"secret" not in rejected.content

    version.raw_file_path = str(raw)
    db_session.commit()
    legacy = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=contributor_headers)
    assert legacy.status_code == 200
    assert legacy.content == raw.read_bytes()
    assert legacy.content.startswith(
        b"participant_id,age,sex,region,visit_date,outcome,weight_kg,notes"
    )
    assert b"participant_id" in legacy.content


def test_description_is_optional_but_other_upload_fields_are_enforced(
    client: TestClient, db_session: Session
) -> None:
    contributor = create_user(db_session, "optional-description@example.org", UserRole.CONTRIBUTOR)
    headers = login(client, contributor.email)

    empty_id = upload_test_dataset(client, headers, description=None)
    empty_record = db_session.get(Dataset, empty_id)
    assert empty_record is not None
    assert empty_record.description == ""

    filled_id = upload_test_dataset(client, headers, description="Synthetic cohort with a clear description.")
    filled_record = db_session.get(Dataset, filled_id)
    assert filled_record is not None
    assert filled_record.description == "Synthetic cohort with a clear description."

    invalid = client.post(
        "/api/v1/datasets/",
        headers=headers,
        files={"file": ("missing-title.csv", b"age\n34\n", "text/csv")},
        data={"metadata": json.dumps({"domain": "Women's health", "age_range": "18-65 years"})},
    )
    assert invalid.status_code == 422, invalid.text


def test_dataset_deletion_checks_permissions_cleanup_and_preserves_unrelated_data(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, "delete-owner@example.org", UserRole.CONTRIBUTOR)
    other = create_user(db_session, "delete-other@example.org", UserRole.CONTRIBUTOR)
    create_user(db_session, "delete-admin@example.org", UserRole.ADMINISTRATOR)
    owner_headers = login(client, owner.email)
    other_headers = login(client, other.email)

    dataset_id = upload_test_dataset(client, owner_headers, description=None)
    unrelated_id = upload_test_dataset(client, owner_headers, description="Unrelated retained dataset.")

    unrelated = db_session.get(Dataset, unrelated_id)
    assert unrelated is not None
    unrelated.source_repository_dataset_id = dataset_id
    db_session.add(
        AccessRequest(
            id=str(uuid4()),
            dataset_id=dataset_id,
            requester_id=other.id,
            project_title="Deletion test request",
            purpose="Synthetic test of governed access cleanup.",
        )
    )
    db_session.commit()

    wrong = delete_test_dataset(client, f"/api/v1/datasets/{dataset_id}", owner_headers, "Delete")
    assert wrong.status_code == 422, wrong.text
    unauthorized = delete_test_dataset(client, f"/api/v1/datasets/{dataset_id}", other_headers)
    assert unauthorized.status_code == 403, unauthorized.text
    missing = delete_test_dataset(client, "/api/v1/datasets/does-not-exist", owner_headers)
    assert missing.status_code == 404, missing.text
    assert db_session.get(Dataset, dataset_id) is not None

    deleted = delete_test_dataset(client, f"/api/v1/datasets/{dataset_id}", owner_headers)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["datasetId"] == dataset_id
    assert deleted.json()["deletedFiles"] >= 1

    db_session.expire_all()
    assert db_session.get(Dataset, dataset_id) is None
    assert db_session.get(Dataset, unrelated_id) is not None
    retained = db_session.get(Dataset, unrelated_id)
    assert retained is not None
    assert retained.source_repository_dataset_id is None
    assert db_session.scalar(select(ETLJob).where(ETLJob.dataset_id == dataset_id)) is None
    assert db_session.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)) is None
    assert db_session.scalar(select(DatasetMetadata).where(DatasetMetadata.dataset_id == dataset_id)) is None
    assert db_session.scalar(select(AccessRequest).where(AccessRequest.dataset_id == dataset_id)) is None
    assert db_session.scalar(
        select(AuditLog).where(AuditLog.action == "dataset.deleted", AuditLog.resource_id == dataset_id)
    ) is not None

    detail = client.get(f"/api/v1/datasets/{dataset_id}", headers=owner_headers)
    assert detail.status_code == 404, detail.text
    listed = client.get("/api/v1/datasets/", headers=owner_headers)
    assert dataset_id not in [item["id"] for item in listed.json()]
    assert unrelated_id in [item["id"] for item in listed.json()]


def test_dataset_deletion_reports_storage_failure(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    contributor = create_user(db_session, "delete-failure@example.org", UserRole.CONTRIBUTOR)
    headers = login(client, contributor.email)
    dataset_id = upload_test_dataset(client, headers, description=None)

    def fail_unlink(self: Path, *args, **kwargs) -> None:
        raise OSError("disk is read-only")

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    failed = delete_test_dataset(client, f"/api/v1/datasets/{dataset_id}", headers)
    assert failed.status_code == 500, failed.text
    assert "disk is read-only" in failed.text
    assert db_session.get(Dataset, dataset_id) is not None
