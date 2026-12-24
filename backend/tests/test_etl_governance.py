import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Dataset, DatasetVersion, ETLJob
from app.models.enums import JobStatus, UserRole
from app.services.job_service import claim_job
from app.services.storage_service import StorageService
from tests.test_workflows import create_user, login

SYNTHETIC_CSV = (
    "participant_id,age,sex,region,visit_date,outcome,weight_kg,notes\n"
    "P001,34,Female,England,2025-01-01,0,61.2,ok\n"
    "P002,29,Female,England,2025-01-02,1,58.0,follow-up\n"
    "P003,,Male,Scotland,2025-01-03,0,70.5,missing age\n"
    "P004,41,Male,Wales,not-a-date,1,82.1,date issue\n"
    "P005,34,Female,England,2025-01-01,0,61.2,ok\n"
)


def metadata(title: str = "Synthetic governance cohort", **overrides) -> dict:
    payload = {
        "title": title,
        "description": "Synthetic data only; no real patient records.",
        "domain": "Women's health",
        "access": "Controlled",
        "tags": ["synthetic"],
        "age_range": "18-45 years",
        "geography": ["England"],
        "study_design": "Retrospective cohort",
        "license": "Synthetic research use only",
        "ethics_approved": True,
        "data_dictionary_available": True,
        "intended_tasks": ["Synthetic classification"],
        "label_column": "outcome",
        "research_task": "Synthetic classification",
    }
    payload.update(overrides)
    return payload


def contributor_headers(
    client: TestClient,
    db_session: Session,
    email: str = "etl-contributor@example.org",
) -> dict[str, str]:
    create_user(db_session, email, UserRole.CONTRIBUTOR)
    return login(client, email)


def upload(
    client: TestClient,
    headers: dict[str, str],
    content: str | bytes,
    title: str = "Synthetic governance cohort",
    **metadata_overrides,
) -> dict:
    if isinstance(content, str):
        content = content.encode("utf-8")
    response = client.post(
        "/api/v1/datasets/",
        headers=headers,
        files={"file": ("synthetic.csv", content, "text/csv")},
        data={"metadata": json.dumps(metadata(title, **metadata_overrides))},
    )
    assert response.status_code == 201, response.text
    job = client.get(f"/api/v1/etl/jobs/{response.json()['jobId']}", headers=headers)
    assert job.status_code == 200, job.text
    assert job.json()["progress"] == 10
    return response.json()


def profile(client: TestClient, headers: dict[str, str], job_id: str) -> dict:
    response = client.post(f"/api/v1/etl/jobs/{job_id}/profile", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["progress"] == 30
    return response.json()


def decisions_for(job: dict, overrides: dict[str, dict] | None = None) -> list[dict]:
    overrides = overrides or {}
    result = []
    for item in job["mappings"]:
        source = item["source"]
        if source in overrides:
            result.append({"source": source, **overrides[source]})
            continue
        target = item["target"]
        result.append(
            {
                "source": source,
                "decision": "Approved" if target else "Unmapped",
                "target": target,
                "note": "Synthetic review decision",
            }
        )
    return result


def approve_and_prepare(
    client: TestClient,
    headers: dict[str, str],
    job_id: str,
    overrides: dict | None = None,
) -> dict:
    return profile(client, headers, job_id)


def run_job(client: TestClient, headers: dict[str, str], job_id: str) -> dict:
    response = client.post(f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"})
    assert response.status_code == 200, response.text
    job = client.get(f"/api/v1/etl/jobs/{job_id}", headers=headers)
    assert job.status_code == 200, job.text
    assert job.json()["progress"] == 100
    return job.json()


def test_etl_admin_can_view_and_list_other_users_jobs(client: TestClient, db_session: Session) -> None:
    owner_headers = contributor_headers(client, db_session, "etl-owner-access@example.org")
    other_headers = contributor_headers(client, db_session, "etl-other-access@example.org")
    job_id = upload(client, owner_headers, SYNTHETIC_CSV, "Admin access cohort")["jobId"]
    create_user(db_session, "etl-admin-access@example.org", UserRole.ADMINISTRATOR)
    admin_headers = login(client, "etl-admin-access@example.org")

    detail_path = f"/api/v1/etl/jobs/{job_id}"
    assert client.get(detail_path, headers=owner_headers).status_code == 200
    assert client.get(detail_path, headers=other_headers).status_code == 403
    assert client.get(detail_path, headers=admin_headers).status_code == 200

    def job_ids(headers: dict[str, str]) -> list[str]:
        response = client.get("/api/v1/etl/jobs", headers=headers)
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()]

    assert job_id in job_ids(owner_headers)
    assert job_id not in job_ids(other_headers)
    assert job_id in job_ids(admin_headers)


def test_job_list_omits_heavy_job_details(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "etl-list-compact@example.org")
    job_id = upload(client, headers, SYNTHETIC_CSV, "Compact list cohort")["jobId"]
    stored = db_session.get(ETLJob, job_id)
    assert stored is not None
    stored.profile_json = {"columns": [{"name": "heavy-profile-column"}]}
    stored.suggested_mapping_json = [{"source": "heavy-mapping-source", "target": "target"}]
    db_session.commit()

    detail = client.get(f"/api/v1/etl/jobs/{job_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["profile"]["columns"][0]["name"] == "heavy-profile-column"

    listed = client.get("/api/v1/etl/jobs", headers=headers)
    assert listed.status_code == 200, listed.text
    item = next(job for job in listed.json() if job["id"] == job_id)
    assert "logs" not in item
    assert "mappings" not in item
    assert "profile" not in item
    assert "transformationSummary" not in item
    assert "etlQualityReport" not in item
    assert "heavy-profile-column" not in json.dumps(item)
    assert "heavy-mapping-source" not in json.dumps(item)


def test_upload_creates_queued_job_without_approvals(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session)
    payload = upload(client, headers, SYNTHETIC_CSV)
    job_id = payload["jobId"]

    job = client.get(f"/api/v1/etl/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "Queued"
    assert all(item["decision"] is None for item in job["mappings"])

    stored = db_session.get(ETLJob, job_id)
    assert stored is not None and stored.approved_mapping_json == {}

    blocked = client.post(f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"})
    assert blocked.status_code == 409

    profiled = profile(client, headers, job_id)
    assert profiled["status"] == "Approved"
    assert profiled["profile"]["row_count"] == 5
    assert profiled["mappings"]
    assert all(item["decision"] in {"Approved", "Unmapped"} for item in profiled["mappings"])
    assert profiled["profile"]["etlOptions"]["medicalOnly"] is False
    assert profiled["profile"]["medicalFilter"]["columnsRetained"] == 8
    assert profiled["profile"]["medicalFilter"]["columnsExcluded"] == 0


def test_profile_auto_approves_high_confidence_mappings_and_preserves_columns(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session)
    job_id = upload(client, headers, SYNTHETIC_CSV)["jobId"]
    profiled = profile(client, headers, job_id)

    assert profiled["status"] == "Approved"
    assert profiled["approvedBy"]
    mappings = {item["source"]: item for item in profiled["mappings"]}
    assert set(mappings) == {
        "participant_id",
        "age",
        "sex",
        "region",
        "visit_date",
        "outcome",
        "weight_kg",
        "notes",
    }
    assert mappings["age"]["target"] == "age_years"
    assert mappings["sex"]["target"] == "sex_at_birth"
    assert mappings["weight_kg"]["target"] == "weight_kg"
    assert profiled["profile"]["preservation"]["columnsPreserved"] is True
    assert profiled["profile"]["preservation"]["rowsPreserved"] is True


def test_rejected_mapping_leaves_source_unmapped(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session)
    job_id = upload(client, headers, SYNTHETIC_CSV)["jobId"]
    profiled = profile(client, headers, job_id)
    overrides = {"age": {"decision": "Rejected", "target": None, "note": "Age meaning is unclear"}}
    saved = client.post(
        f"/api/v1/etl/jobs/{job_id}/mappings",
        headers=headers,
        json=decisions_for(profiled, overrides),
    )
    assert saved.status_code == 200
    age_mapping = next(item for item in saved.json()["mappings"] if item["source"] == "age")
    assert age_mapping["target"] == ""
    assert age_mapping["decision"] == "Rejected"
    approved = client.post(f"/api/v1/etl/jobs/{job_id}/approve", headers=headers, json={})
    assert approved.status_code == 200
    stored = db_session.get(ETLJob, job_id)
    assert stored is not None and stored.approved_mapping_json["age"] is None


def test_ambiguous_dates_are_preserved_and_flagged(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "dates@example.org")
    content = "participant_id,visit_date,age\nP001,03/04/2025,34\nP002,2025-01-02,29\n"
    job_id = upload(client, headers, content, "Synthetic date cohort")["jobId"]
    approve_and_prepare(client, headers, job_id)
    finished = run_job(client, headers, job_id)

    assert finished["profile"]["preservation"]["columnsPreserved"] is True
    assert finished["profile"]["preservation"]["rowsPreserved"] is True
    assert finished["transformationSummary"]["warnings"].get("visit_date") == 1

    version = db_session.scalar(
        select(DatasetVersion).join(Dataset).where(Dataset.title == "Synthetic date cohort")
    )
    assert version is not None and version.processed_file_path
    processed = StorageService(client.app.state.settings).resolve(
        version.processed_file_path, kind="processed"
    ).read_text(encoding="utf-8")
    assert processed.splitlines()[0] == "participant_id,visit_date,age"
    assert "03/04/2025" in processed
    assert "2025-01-02" in processed


def test_duplicate_column_names_rejected(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "duplicates@example.org")
    response = client.post(
        "/api/v1/datasets/",
        headers=headers,
        files={"file": ("duplicate.csv", b"participant_id,participant_id\nP001,P002\n", "text/csv")},
        data={"metadata": json.dumps(metadata("Synthetic duplicate headers"))},
    )
    assert response.status_code == 422
    assert "Duplicate CSV column names" in response.json()["detail"]
    assert db_session.scalar(select(Dataset).where(Dataset.title == "Synthetic duplicate headers")) is None


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"a,b\n1,2,3\n4,5\n", "Malformed CSV"),
        (b"a,b\n\xff,2\n", "UTF-8"),
    ],
)
def test_malformed_csv_rejected(client: TestClient, db_session: Session, content: bytes, message: str) -> None:
    headers = contributor_headers(client, db_session, f"invalid-{abs(hash(content))}@example.org")
    response = client.post(
        "/api/v1/datasets/",
        headers=headers,
        files={"file": ("invalid.csv", content, "text/csv")},
        data={"metadata": json.dumps(metadata("Synthetic invalid file"))},
    )
    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_atomic_publish_preserves_previous_output(tmp_path: Path) -> None:
    storage = StorageService(
        Settings(
            environment="test",
            raw_storage_dir=tmp_path / "raw",
            processed_storage_dir=tmp_path / "processed",
        )
    )
    target = storage.processed_target("dataset-1", "version-1", "processed.csv")
    storage.publish_processed_batch(
        "dataset-1",
        "version-1",
        [("processed.csv", b"previous", lambda path: None)],
    )
    assert target.read_bytes() == b"previous"

    def fail(_: Path) -> None:
        raise ValueError("validation failed")

    with pytest.raises(ValueError, match="validation failed"):
        storage.publish_processed_batch(
            "dataset-1",
            "version-1",
            [("processed.csv", b"partial", fail)],
        )
    assert target.read_bytes() == b"previous"
    assert not list(target.parent.glob("*.tmp"))
    assert not list(target.parent.glob(".*.tmp"))

    storage.publish_processed_batch(
        "dataset-1",
        "version-1",
        [("processed.csv", b"updated", lambda path: None)],
    )
    assert target.read_bytes() == b"updated"
    assert len(list(target.parent.glob("*processed.csv"))) == 1

    with pytest.raises(ValueError, match="Unsafe storage path"):
        storage.processed_target("../escape", "version-1", "processed.csv")


def test_job_lock_prevents_double_run(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "locks@example.org")
    job_id = upload(client, headers, SYNTHETIC_CSV, "Synthetic lock cohort")["jobId"]
    approve_and_prepare(client, headers, job_id)
    job = db_session.get(ETLJob, job_id)
    assert job is not None

    assert claim_job(
        db_session,
        job,
        expected={JobStatus.APPROVED},
        next_status=JobStatus.RUNNING,
        stage="extract",
        progress=20,
    )
    blocked = client.post(f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"})
    assert blocked.status_code == 409
    assert not claim_job(
        db_session,
        job,
        expected={JobStatus.APPROVED},
        next_status=JobStatus.RUNNING,
        stage="extract",
        progress=20,
    )


def test_cancel_and_reject_lifecycle(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "lifecycle@example.org")
    create_user(db_session, "lifecycle-admin@example.org", UserRole.ADMINISTRATOR)
    admin_headers = login(client, "lifecycle-admin@example.org")

    job_id = upload(client, headers, SYNTHETIC_CSV, "Synthetic cancel cohort")["jobId"]
    cancelled = client.post(f"/api/v1/etl/jobs/{job_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "Cancelled"
    blocked = client.post(f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"})
    assert blocked.status_code == 409

    other_id = upload(client, headers, SYNTHETIC_CSV, "Synthetic reject cohort")["jobId"]
    rejected = client.post(
        f"/api/v1/etl/jobs/{other_id}/reject",
        headers=admin_headers,
        json={"reason": "Synthetic policy rejection"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "Rejected"
    assert rejected.json()["rejectionReason"] == "Synthetic policy rejection"


def test_exact_duplicate_rows_are_reported_and_preserved_by_default(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "duplicates-rows@example.org")
    content = (
        "participant_id,age,sex,diagnosis\n"
        "P001,34,Female,Hypertension\n"
        "P002,,Male,Diabetes\n"
        "P001,34,Female,Hypertension\n"
        "P003,34,Female,Diabetes\n"
    )
    payload = upload(client, headers, content, "Synthetic duplicate rows")
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)
    finished = run_job(client, headers, job_id)

    summary = finished["transformationSummary"]
    report = finished.get("etlQualityReport") or summary.get("etlQualityReport") or {}
    assert summary["duplicates"] == 1
    assert summary["duplicatesRemoved"] == 0
    assert summary["rowsIn"] == 4
    assert summary["rowsOut"] == 3
    assert report["rowsBefore"] == 4
    assert report["rowsAfter"] == 3
    assert report["duplicatesDetected"] == 1
    assert report["duplicatesRemoved"] == 0
    assert report["deduplicationEnabled"] is False
    assert report["preservation"]["rowsPreserved"] is False
    assert report["preservation"]["columnsPreserved"] is True
    assert set(report.get("retainedColumns") or []) == {
        "participant_id",
        "age",
        "sex",
        "diagnosis",
    }
    assert report.get("verificationPassed") is True

    version = db_session.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id))
    assert version is not None and version.processed_file_path
    lines = StorageService(client.app.state.settings).resolve(
        version.processed_file_path, kind="processed"
    ).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4  # header + 3 rows after majority cleanup
    assert lines[0] == "participant_id,age,sex,diagnosis"
    assert "_duplicate_record" not in lines[0]
    assert "_source_row_number" not in lines[0]
    assert lines.count("P001,34,Female,Hypertension") == 2

    detail = client.get(f"/api/v1/datasets/{dataset_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["records"] == 3


def test_exact_duplicate_rows_can_be_removed_when_opted_in(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "duplicates-opt-in@example.org")
    content = (
        "participant_id,age,sex,diagnosis\n"
        "P001,34,Female,Hypertension\n"
        "P002,,Male,Diabetes\n"
        "P001,34,Female,Hypertension\n"
        "P003,34,Female,Diabetes\n"
    )
    payload = upload(
        client,
        headers,
        content,
        "Synthetic duplicate removal",
        removeDuplicates=True,
    )
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)
    finished = run_job(client, headers, job_id)

    summary = finished["transformationSummary"]
    report = finished.get("etlQualityReport") or summary.get("etlQualityReport") or {}
    assert summary["duplicates"] == 1
    assert summary["duplicatesRemoved"] == 1
    assert summary["rowsIn"] == 4
    assert summary["rowsOut"] == 2
    assert report["rowsBefore"] == 4
    assert report["rowsAfter"] == 2
    assert report["duplicatesRemoved"] == 1
    assert report["deduplicationEnabled"] is True
    assert report.get("verificationPassed") is True

    version = db_session.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id))
    assert version is not None and version.processed_file_path
    lines = StorageService(client.app.state.settings).resolve(
        version.processed_file_path, kind="processed"
    ).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3  # header + 2 rows
    assert lines[0] == "participant_id,age,sex,diagnosis"
    assert lines.count("P001,34,Female,Hypertension") == 1

def test_no_duplicate_repository_entry_on_etl_retry(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "retry@example.org")
    payload = upload(client, headers, SYNTHETIC_CSV, "Synthetic retry cohort")
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)
    first = run_job(client, headers, job_id)
    assert first["status"] == "Completed"
    version_query = select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)
    versions_after_first = db_session.scalars(version_query).all()
    second = run_job(client, headers, job_id)
    assert second["status"] == "Completed"
    assert second["id"] == job_id
    versions_after_second = db_session.scalars(version_query).all()
    assert len(versions_after_second) == len(versions_after_first)
    processed_versions = [v for v in versions_after_second if v.processed_file_path]
    assert len(processed_versions) == 1


def test_failed_etl_does_not_publish_partial_processed_dataset(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import etl_service

    headers = contributor_headers(client, db_session, "fail-no-partial@example.org")
    payload = upload(client, headers, SYNTHETIC_CSV, "Synthetic fail cohort")
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)

    original = etl_service.verify_processed_output

    def boom(*args, **kwargs):
        raise ValueError("forced verification failure")

    monkeypatch.setattr(etl_service, "verify_processed_output", boom)
    response = client.post(f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"})
    assert response.status_code == 422
    job = client.get(f"/api/v1/etl/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "Failed"
    versions = db_session.scalars(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)).all()
    assert all(not v.processed_file_path for v in versions)
    processed_dir = StorageService(client.app.state.settings).processed_root / dataset_id[:2] / dataset_id
    assert not list(processed_dir.glob("*-processed.csv"))
    assert not list(processed_dir.glob("*-transform-log.json"))
    assert not list(processed_dir.glob(".*.tmp"))
    assert not list(processed_dir.glob(".*.restore"))
    dataset = client.get(f"/api/v1/datasets/{dataset_id}", headers=headers).json()
    assert dataset["status"] != "Available"

    monkeypatch.setattr(etl_service, "verify_processed_output", original)


def test_failed_version_creation_discards_processed_artifacts(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import etl_service

    headers = contributor_headers(client, db_session, "fail-version@example.org")
    payload = upload(client, headers, SYNTHETIC_CSV, "Synthetic version failure cohort")
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)

    def boom(*args, **kwargs):
        raise ValueError("forced version creation failure")

    monkeypatch.setattr(etl_service, "create_processed_version", boom)
    response = client.post(f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"})
    assert response.status_code == 422
    job = client.get(f"/api/v1/etl/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "Failed"
    assert all(
        not version.processed_file_path
        for version in db_session.scalars(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)).all()
    )
    processed_dir = StorageService(client.app.state.settings).processed_root / dataset_id[:2] / dataset_id
    assert not list(processed_dir.glob("*-processed.csv"))
    assert not list(processed_dir.glob("*-transform-log.json"))


def test_failed_etl_job_retry_reuses_job_and_dataset(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import etl_service

    headers = contributor_headers(client, db_session, "retry-failed@example.org")
    payload = upload(client, headers, SYNTHETIC_CSV, "Synthetic failed retry cohort")
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    dataset_count = len(db_session.scalars(select(Dataset)).all())
    approve_and_prepare(client, headers, job_id)

    original = etl_service.verify_processed_output

    def boom(*args, **kwargs):
        raise ValueError("forced verification failure")

    monkeypatch.setattr(etl_service, "verify_processed_output", boom)
    failed = client.post(f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"})
    assert failed.status_code == 422
    monkeypatch.setattr(etl_service, "verify_processed_output", original)

    retried = client.post(f"/api/v1/etl/jobs/{job_id}/retry", headers=headers)
    assert retried.status_code == 200, retried.text
    assert retried.json()["id"] == job_id
    assert retried.json()["status"] == "Approved"
    assert retried.json()["progress"] == 10

    finished = run_job(client, headers, job_id)
    assert finished["id"] == job_id
    assert finished["status"] == "Completed"
    assert len(db_session.scalars(select(Dataset)).all()) == dataset_count
    assert client.get(f"/api/v1/datasets/{dataset_id}", headers=headers).status_code == 200

    blocked = client.post(f"/api/v1/etl/jobs/{job_id}/retry", headers=headers)
    assert blocked.status_code == 409


def test_repo_download_returns_preserved_processed_output(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "download-processed@example.org")
    content = (
        "participant_id,age,sex,diagnosis,notes\n"
        "P001,34,Female,Hypertension,free text\n"
        "P001,34,Female,Hypertension,free text\n"
        "P002,40,Male,Diabetes,another note\n"
    )
    payload = upload(client, headers, content, "Synthetic download cohort")
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)

    download = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=headers)
    assert download.status_code == 200
    frame = pd.read_csv(pd.io.common.BytesIO(download.content))
    assert list(frame.columns) == ["participant_id", "age", "sex", "diagnosis", "notes"]
    assert len(frame) == 3
    assert int(frame.duplicated().sum()) == 1
    assert frame["participant_id"].astype(str).str.startswith("P00").all()


def test_repo_download_can_request_medical_only_deduped_output(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "download-opt-in@example.org")
    content = (
        "participant_id,age,sex,diagnosis,notes\n"
        "P001,34,Female,Hypertension,free text\n"
        "P001,34,Female,Hypertension,free text\n"
        "P002,40,Male,Diabetes,another note\n"
    )
    payload = upload(
        client,
        headers,
        content,
        "Synthetic opt-in download cohort",
        medicalOnly=True,
        removeDuplicates=True,
    )
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)

    download = client.get(f"/api/v1/datasets/{dataset_id}/download", headers=headers)
    assert download.status_code == 200
    frame = pd.read_csv(pd.io.common.BytesIO(download.content))
    assert list(frame.columns) == ["age", "sex", "diagnosis"]
    assert len(frame) == 2
    assert not frame.duplicated().any()
    assert not frame.astype(str).apply(lambda column: column.str.contains("P00", regex=False)).any().any()


def test_repo_preview_returns_preserved_rows_and_quality(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "preview-processed@example.org")
    content = (
        "participant_id,age,sex,diagnosis,notes\n"
        "P001,34,Female,Hypertension,free text\n"
        "P001,34,Female,Hypertension,free text\n"
        "P002,40,Male,Diabetes,another note\n"
    )
    payload = upload(client, headers, content, "Synthetic preview cohort")
    dataset_id = payload["dataset"]["id"]
    job_id = payload["jobId"]
    approve_and_prepare(client, headers, job_id)
    run_job(client, headers, job_id)

    response = client.get(f"/api/v1/datasets/{dataset_id}/preview", headers=headers, params={"limit": 10})
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["datasetId"] == dataset_id
    assert preview["kind"] == "Processed"
    assert preview["columns"] == ["participant_id", "age", "sex", "diagnosis", "notes"]
    assert preview["totalRows"] == 3
    assert preview["totalColumns"] == 5
    assert preview["truncated"] is False
    assert preview["rows"] == [
        {
            "participant_id": "P001",
            "age": "34",
            "sex": "Female",
            "diagnosis": "Hypertension",
            "notes": "free text",
        },
        {
            "participant_id": "P001",
            "age": "34",
            "sex": "Female",
            "diagnosis": "Hypertension",
            "notes": "free text",
        },
        {
            "participant_id": "P002",
            "age": "40",
            "sex": "Male",
            "diagnosis": "Diabetes",
            "notes": "another note",
        },
    ]
    assert preview["verification"]["passed"] is True
    assert preview["etlQualityReport"]["duplicatesRemoved"] == 0
    assert preview["etlQualityReport"]["duplicatesDetected"] == 1
    assert preview["etlQualityReport"]["columnsComparedForDuplicates"] == [
        "participant_id",
        "age",
        "sex",
        "diagnosis",
        "notes",
    ]


def test_repo_preview_returns_original_rows_before_etl(client: TestClient, db_session: Session) -> None:
    headers = contributor_headers(client, db_session, "preview-original@example.org")
    payload = upload(client, headers, SYNTHETIC_CSV, "Synthetic original preview")
    dataset_id = payload["dataset"]["id"]

    response = client.get(f"/api/v1/datasets/{dataset_id}/preview", headers=headers, params={"limit": 10})
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["datasetId"] == dataset_id
    original_version = db_session.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id))
    assert original_version is not None
    assert preview["versionId"] == original_version.id
    assert preview["kind"] == "Original"
    assert preview["columns"] == [
        "participant_id",
        "age",
        "sex",
        "region",
        "visit_date",
        "outcome",
        "weight_kg",
        "notes",
    ]
    assert preview["totalRows"] == 5
    assert preview["totalColumns"] == 8
    assert preview["rows"][0]["participant_id"] == "P001"
    assert preview["rows"][2]["age"] is None
