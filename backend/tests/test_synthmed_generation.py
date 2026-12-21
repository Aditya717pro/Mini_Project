from __future__ import annotations

import hashlib
import io
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.audit import AuditLog
from app.models.enums import UserRole
from app.models.user import User
from app.synthmed.models import SynthMedGeneratedDataset, SynthMedGenerationJob, SynthMedSourceDataset
from app.synthmed.services import condition_service, generation_service
from app.synthmed.services.dataset_service import json_safe
from app.synthmed.services.storage_service import SynthMedStorageService

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
UPLOAD = "/api/v1/synthmed/upload"
API = "/api/v1/synthmed"

FICTIONAL_CSV = (
    b"patient_id,age,cholesterol,diagnosis,visit_date,smoker\n"
    b"P0001,34,180.5,stable,2025-01-01,true\n"
    b"P0002,41,195.0,review,2025-01-02,false\n"
    b"P0003,27,164.2,stable,2025-01-03,true\n"
    b"P0004,53,221.8,acute,2025-01-04,false\n"
    b"P0005,38,188.4,stable,2025-01-05,true\n"
    b"P0006,45,205.1,review,2025-01-06,false\n"
    b"P0007,31,171.6,stable,2025-01-07,true\n"
    b"P0008,49,215.3,acute,2025-01-08,false\n"
    b"P0009,36,,stable,2025-01-09,true\n"
    b"P0010,58,232.7,review,2025-01-10,false\n"
    b"P0011,29,166.8,stable,2025-01-11,true\n"
    b"P0012,47,209.4,review,2025-01-12,false\n"
    b"P0013,33,177.2,stable,2025-01-13,true\n"
    b"P0014,55,225.9,acute,2025-01-14,false\n"
    b"P0015,42,198.6,review,2025-01-15,true\n"
    b"P0016,26,160.3,stable,2025-01-16,false\n"
    b"P0017,51,218.1,acute,2025-01-17,true\n"
    b"P0018,39,190.7,stable,2025-01-18,false\n"
    b"P0019,44,203.5,review,2025-01-19,true\n"
    b"P0020,30,169.9,stable,2025-01-20,false\n"
)

RANGE_CSV = (
    b"age,tumor-size,breast-quad,menopause,Class\n"
    b"20-29,0-4,left,pre,no-recurrence-events\n"
    b"30-39,5-9,right,post,recurrence-events\n"
    b"40-49,10-14,central,pre,no-recurrence-events\n"
    b"50-59,15-19,left,post,recurrence-events\n"
    b"20-29,5-9,right,pre,no-recurrence-events\n"
    b"30-39,10-14,central,post,recurrence-events\n"
    b"40-49,15-19,left,pre,no-recurrence-events\n"
    b"50-59,0-4,right,post,recurrence-events\n"
    b"20-29,10-14,central,pre,no-recurrence-events\n"
    b"30-39,15-19,left,post,recurrence-events\n"
    b"40-49,0-4,right,pre,no-recurrence-events\n"
    b"50-59,5-9,central,post,recurrence-events\n"
    b"20-29,15-19,left,pre,no-recurrence-events\n"
    b"30-39,0-4,right,post,recurrence-events\n"
    b"40-49,5-9,central,pre,no-recurrence-events\n"
    b"50-59,10-14,left,post,recurrence-events\n"
    b"20-29,0-4,right,pre,no-recurrence-events\n"
    b"30-39,5-9,central,post,recurrence-events\n"
    b"40-49,10-14,left,pre,no-recurrence-events\n"
)

IDENTIFIER_ONLY_CSV = "patient_id\n" + "".join(f"P{i:04d}\n" for i in range(12))


def register_user(client: TestClient, email: str) -> None:
    response = client.post(
        REGISTER,
        json={
            "email": email,
            "password": "SynthMedTest!42",
            "full_name": "CTGAN Tester",
            "organisation": "Test Lab",
            "title": "Researcher",
        },
    )
    assert response.status_code == 201, response.text


def auth_headers(client: TestClient, email: str) -> dict[str, str]:
    response = client.post(LOGIN, json={"email": email, "password": "SynthMedTest!42"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def upload(client: TestClient, headers: dict[str, str], content: bytes, name: str = "fictional_cohort.csv") -> str:
    response = client.post(
        UPLOAD,
        headers=headers,
        data={"dataset_name": "Fictional cohort", "description": "Fictional test data"},
        files={"file": (name, content, "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()["dataset"]["id"]


def start_job(client: TestClient, headers: dict[str, str], source_id: str, **overrides) -> dict:
    payload = {
        "sourceDatasetId": source_id,
        "datasetName": "Fictional synthetic cohort",
        "generationStrategy": "DistributionBased",
        "selectedColumns": ["patient_id", "age", "cholesterol", "diagnosis"],
        "categoricalColumns": ["diagnosis"],
        "numericalColumns": ["age", "cholesterol"],
        "identifierColumns": ["patient_id"],
        "primaryKey": "patient_id",
        "seed": 7,
        "epochs": 1,
        "batchSize": 20,
        "recordCount": 8,
        "preserveMissingness": True,
    }
    payload.update(overrides)
    response = client.post(f"{API}/generation/start", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_ctgan_workflow_end_to_end(app: FastAPI, client: TestClient, db_session: Session) -> None:
    register_user(client, "ctgan-owner@example.test")
    headers = auth_headers(client, "ctgan-owner@example.test")
    source_id = upload(client, headers, FICTIONAL_CSV)

    source_metadata = client.get(f"{API}/sources/{source_id}", headers=headers)
    assert source_metadata.status_code == 200, source_metadata.text
    assert source_metadata.json()["datasetName"] == "Fictional cohort"

    analysis_response = client.post(f"{API}/generation/analyse/{source_id}", headers=headers)
    assert analysis_response.status_code == 200, analysis_response.text
    analysis = analysis_response.json()
    assert analysis["datasetName"] == "Fictional cohort"
    assert analysis["totalRecords"] == 20
    assert analysis["totalColumns"] == 4
    assert set(analysis["approvedOutputColumns"]) == {"age", "cholesterol", "diagnosis", "smoker"}
    assert "patient_id" in analysis["excludedColumnNames"]
    assert "visit_date" in analysis["excludedColumnNames"]
    assert "age" in analysis["numericalColumns"]
    assert "diagnosis" in analysis["categoricalColumns"]
    assert analysis["generationReady"] is True

    job = start_job(client, headers, source_id)
    assert job["status"] == "Completed", db_session.get(SynthMedGenerationJob, job["id"]).error_json
    assert job["progressPercent"] == 100
    assert job["progressOperation"] == "Completed"
    assert job["modelName"] == "SDV CTGANSynthesizer"
    assert job["requestedRecordCount"] == 8
    assert job["generatedRecordCount"] == 8
    assert job["epochs"] == 1
    assert job["batchSize"] == 20
    assert job["seed"] == 7
    assert job["generatedDatasetId"]

    generated_id = job["generatedDatasetId"]
    detail_response = client.get(f"{API}/generated/{generated_id}", headers=headers)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["generationJobId"] == job["id"]
    assert detail["recordCount"] == 8
    assert detail["columnCount"] == 4, detail
    assert set(detail["availableFormats"]) == {"CSV", "XLSX", "JSON"}
    assert {"quality", "privacy", "preprocessing", "generation"}.issubset(set(detail["reportTypes"]))

    preview_response = client.get(f"{API}/generated/{generated_id}/preview", headers=headers, params={"pageSize": 3})
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert preview["totalRecords"] == 8
    assert len(preview["rows"]) == 3
    assert "patient_id" not in preview["columns"]
    assert set(preview["columns"]) == {"age", "cholesterol", "diagnosis", "smoker"}

    quality_response = client.get(f"{API}/generated/{generated_id}/quality", headers=headers)
    assert quality_response.status_code == 200, quality_response.text
    quality = quality_response.json()
    assert 0 <= quality["score"] <= 1
    assert quality["report"]["columnLevel"]
    assert quality["report"]["diagnostics"]

    privacy_response = client.get(f"{API}/generated/{generated_id}/privacy", headers=headers)
    assert privacy_response.status_code == 200, privacy_response.text
    privacy = privacy_response.json()
    assert privacy["report"]["exactOverlapRecords"] == 0
    assert privacy["report"]["syntheticDuplicateRecords"] == 0
    assert "No differential privacy mechanism is implemented." in privacy["report"]["limitations"]

    for file_format, content_type in [
        ("CSV", "text/csv"),
        ("XLSX", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("JSON", "application/json"),
    ]:
        download = client.get(
            f"{API}/generated/{generated_id}/download", headers=headers, params={"file_format": file_format}
        )
        assert download.status_code == 200, download.text
        assert download.headers["content-type"].startswith(content_type)
        assert len(download.content) > 20

    for report_type in ("generation", "preprocessing", "quality", "privacy"):
        report_download = client.get(f"{API}/generated/{generated_id}/reports/{report_type}/download", headers=headers)
        assert report_download.status_code == 200, report_download.text
        assert report_download.json()

    export = client.post(f"{API}/generated/{generated_id}/export", headers=headers, json={"format": "JSON"})
    assert export.status_code == 200, export.text
    assert export.json()["format"] == "JSON"

    jobs = client.get(f"{API}/generation/jobs", headers=headers)
    assert jobs.status_code == 200
    assert [item["id"] for item in jobs.json()] == [job["id"]]

    job_detail = client.get(f"{API}/generation/jobs/{job['id']}", headers=headers)
    assert job_detail.status_code == 200
    assert job_detail.json()["status"] == "Completed"

    source_download = client.get(f"{API}/sources/{source_id}/download", headers=headers)
    assert source_download.status_code == 200
    assert b"patient_id" not in source_download.content
    assert b"visit_date" not in source_download.content
    assert b"age,cholesterol,diagnosis" in source_download.content
    assert db_session.get(SynthMedGenerationJob, job["id"]).error_json is None

    audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == "synthmed.generation_completed", AuditLog.resource_id == job["id"]
        )
    )
    assert audit is not None


def test_numeric_interval_ranges_are_converted_and_clipped(
    client: TestClient, db_session: Session
) -> None:
    register_user(client, "range-owner@example.test")
    headers = auth_headers(client, "range-owner@example.test")
    source_id = upload(client, headers, RANGE_CSV, "ranges.csv")
    columns = ["age", "tumor-size", "breast-quad", "menopause", "Class"]

    analysis_response = client.post(f"{API}/generation/analyse/{source_id}", headers=headers)
    assert analysis_response.status_code == 200, analysis_response.text
    analysis = analysis_response.json()
    assert set(analysis["numericRangeColumns"]) == {"age", "tumor-size"}
    assert analysis["numericRangeDetection"]["applied"] is True

    job = start_job(
        client,
        headers,
        source_id,
        model="GaussianCopula",
        selectedColumns=columns,
        approvedOutputColumns=columns,
        categoricalColumns=["breast-quad", "menopause", "Class"],
        numericalColumns=["age", "tumor-size"],
        identifierColumns=[],
        primaryKey=None,
        recordCount=8,
        seed=11,
        convertNumericRanges=True,
    )
    assert job["status"] == "Completed", db_session.get(SynthMedGenerationJob, job["id"]).error_json

    stored_job = db_session.get(SynthMedGenerationJob, job["id"])
    assert stored_job is not None
    conversions = stored_job.config_json["numericRangeConversions"]
    assert set(conversions["detectedColumns"]) == {"age", "tumor-size"}
    assert conversions["applied"] is True
    constraints = stored_job.config_json["numericRangeConstraints"]
    assert constraints["enabled"] is True
    assert set(constraints["columns"]) == {"age", "tumor-size"}

    download = client.get(
        f"{API}/generated/{job['generatedDatasetId']}/download",
        headers=headers,
        params={"file_format": "CSV"},
    )
    assert download.status_code == 200, download.text
    frame = pd.read_csv(io.BytesIO(download.content))
    assert list(frame.columns) == columns
    for column, lower, upper in (("age", 20, 59), ("tumor-size", 0, 19)):
        numeric = pd.to_numeric(frame[column], errors="coerce")
        assert numeric.notna().all()
        assert numeric.between(lower, upper).all()


def test_numeric_interval_ranges_can_remain_categorical(
    client: TestClient, db_session: Session
) -> None:
    register_user(client, "range-disabled@example.test")
    headers = auth_headers(client, "range-disabled@example.test")
    source_id = upload(client, headers, RANGE_CSV, "ranges-disabled.csv")
    columns = ["age", "tumor-size", "breast-quad", "menopause", "Class"]

    job = start_job(
        client,
        headers,
        source_id,
        model="GaussianCopula",
        selectedColumns=columns,
        approvedOutputColumns=columns,
        categoricalColumns=columns,
        numericalColumns=[],
        identifierColumns=[],
        primaryKey=None,
        recordCount=8,
        seed=13,
        convertNumericRanges=False,
    )
    assert job["status"] == "Completed", db_session.get(SynthMedGenerationJob, job["id"]).error_json

    stored_job = db_session.get(SynthMedGenerationJob, job["id"])
    assert stored_job is not None
    conversions = stored_job.config_json["numericRangeConversions"]
    assert set(conversions["detectedColumns"]) == {"age", "tumor-size"}
    assert conversions["applied"] is False

    download = client.get(
        f"{API}/generated/{job['generatedDatasetId']}/download",
        headers=headers,
        params={"file_format": "CSV"},
    )
    assert download.status_code == 200, download.text
    frame = pd.read_csv(io.BytesIO(download.content))
    age_values = set(frame["age"].dropna().astype(str))
    tumor_values = set(frame["tumor-size"].dropna().astype(str))
    assert age_values <= {"20-29", "30-39", "40-49", "50-59"}
    assert tumor_values <= {"0-4", "5-9", "10-14", "15-19"}


def test_generation_authentication_ownership_and_failure(client: TestClient, db_session: Session) -> None:
    register_user(client, "ctgan-alice@example.test")
    register_user(client, "ctgan-bob@example.test")
    alice = auth_headers(client, "ctgan-alice@example.test")
    bob = auth_headers(client, "ctgan-bob@example.test")
    source_id = upload(client, alice, FICTIONAL_CSV)

    job = start_job(client, alice, source_id)
    generated_id = job["generatedDatasetId"]

    owner_detail = client.get(f"{API}/generation/jobs/{job['id']}", headers=alice)
    assert owner_detail.status_code == 200, owner_detail.text
    owner_jobs = client.get(f"{API}/generation/jobs", headers=alice)
    assert owner_jobs.status_code == 200, owner_jobs.text
    assert job["id"] in [item["id"] for item in owner_jobs.json()]

    for path in [
        f"{API}/generation/jobs/{job['id']}",
        f"{API}/sources/{source_id}/download",
        f"{API}/generated/{generated_id}",
        f"{API}/generated/{generated_id}/preview",
        f"{API}/generated/{generated_id}/quality",
        f"{API}/generated/{generated_id}/privacy",
        f"{API}/generated/{generated_id}/download",
        f"{API}/generated/{generated_id}/reports/quality/download",
    ]:
        assert client.get(path, headers=bob).status_code == 403, path

    bad_source = upload(client, alice, IDENTIFIER_ONLY_CSV, "identifier_only.csv")
    invalid = client.post(
        f"{API}/generation/start",
        headers=alice,
        json={
            "sourceDatasetId": bad_source,
            "datasetName": "Identifier-only cohort",
            "generationStrategy": "DistributionBased",
            "selectedColumns": ["patient_id"],
            "numericalColumns": [],
            "categoricalColumns": [],
            "identifierColumns": ["patient_id"],
            "primaryKey": "patient_id",
            "seed": 7,
            "epochs": 1,
            "batchSize": 20,
            "recordCount": 8,
            "preserveMissingness": True,
        },
    )
    assert invalid.status_code == 422, invalid.text
    assert "No medical output columns remain" in invalid.json()["detail"]


def test_admin_can_view_and_list_other_users_generation_jobs(
    client: TestClient, db_session: Session
) -> None:
    assert UserRole.ADMINISTRATOR.value == "Administrator"
    register_user(client, "ctgan-admin-owner@example.test")
    owner_headers = auth_headers(client, "ctgan-admin-owner@example.test")
    source_id = upload(client, owner_headers, FICTIONAL_CSV)
    job = start_job(client, owner_headers, source_id)

    admin = User(
        email="ctgan-admin@example.test",
        full_name="CTGAN Administrator",
        hashed_password=hash_password("SynthMedTest!42"),
        role=UserRole.ADMINISTRATOR,
        organisation="Test Lab",
        title="Administrator",
    )
    db_session.add(admin)
    db_session.commit()
    db_session.refresh(admin)
    admin_headers = auth_headers(client, "ctgan-admin@example.test")

    detail = client.get(f"{API}/generation/jobs/{job['id']}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == job["id"]

    jobs = client.get(f"{API}/generation/jobs", headers=admin_headers)
    assert jobs.status_code == 200, jobs.text
    assert job["id"] in [item["id"] for item in jobs.json()]


def test_generated_preview_and_download_use_generated_file(
    app: FastAPI, client: TestClient, db_session: Session
) -> None:
    register_user(client, "generated-integrity@example.test")
    headers = auth_headers(client, "generated-integrity@example.test")
    source_id = upload(client, headers, FICTIONAL_CSV)
    job = start_job(client, headers, source_id)
    assert job["status"] == "Completed", job["error"]

    source = db_session.get(SynthMedSourceDataset, source_id)
    generated = db_session.get(SynthMedGeneratedDataset, job["generatedDatasetId"])
    assert source is not None
    assert generated is not None

    storage = SynthMedStorageService(app.state.settings)
    source_path = storage.resolve_source(source.stored_path)
    generated_path = storage.resolve_generated(generated.stored_path)
    assert source_path != generated_path

    stored_bytes = generated_path.read_bytes()
    assert hashlib.sha256(stored_bytes).hexdigest() == generated.checksum_sha256
    assert stored_bytes != FICTIONAL_CSV

    generated_download = client.get(f"{API}/generated/{generated.id}/download", headers=headers)
    assert generated_download.status_code == 200, generated_download.text
    assert generated_download.content == stored_bytes

    preview = client.get(f"{API}/generated/{generated.id}/preview", headers=headers, params={"pageSize": 100})
    assert preview.status_code == 200, preview.text
    assert preview.json()["rows"] == json_safe(pd.read_csv(generated_path).to_dict(orient="records"))

    stored_job = db_session.get(SynthMedGenerationJob, job["id"])
    assert stored_job is not None
    generated_paths = stored_job.config_json["generatedPaths"]
    for file_format in ("CSV", "XLSX", "JSON"):
        response = client.get(
            f"{API}/generated/{generated.id}/download", headers=headers, params={"file_format": file_format}
        )
        assert response.status_code == 200, response.text
        assert response.content == storage.resolve_generated(generated_paths[file_format]).read_bytes()

    source_download = client.get(f"{API}/sources/{source_id}/download", headers=headers)
    assert source_download.status_code == 200, source_download.text
    assert b"patient_id" not in source_download.content
    assert b"visit_date" not in source_download.content
    assert source_path.read_bytes() == FICTIONAL_CSV


def test_conditional_generation_passes_conditions_to_sdv_sampling_api(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_user(client, "conditional-sampling@example.test")
    headers = auth_headers(client, "conditional-sampling@example.test")
    source_id = upload(client, headers, FICTIONAL_CSV)
    captured: list[list[dict]] = []
    base_class = condition_service.MODEL_CLASSES["CTGAN"]

    class RecordingCTGAN(base_class):
        def sample_from_conditions(self, *args, **kwargs):
            conditions = kwargs.get("conditions") or (args[0] if args else [])
            captured.append(
                [{"columnValues": dict(item.column_values), "numRows": item.num_rows} for item in conditions]
            )
            return super().sample_from_conditions(*args, **kwargs)

    monkeypatch.setitem(condition_service.MODEL_CLASSES, "CTGAN", RecordingCTGAN)
    job = start_job(
        client,
        headers,
        source_id,
        generationMode="Conditional",
        conditions=[{"column": "diagnosis", "operator": "eq", "value": "stable", "numRows": 8}],
    )
    assert job["status"] == "Completed", job["error"]
    assert captured
    assert all(
        batch == [{"columnValues": {"diagnosis": "stable"}, "numRows": 8}]
        for batch in captured
    )


def test_automatic_model_selection_runs_a_complete_job(
    client: TestClient, db_session: Session
) -> None:
    email = f"auto-selection-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, FICTIONAL_CSV)

    job = start_job(client, headers, source_id, model="AUTO")
    assert job["status"] == "Completed", job["error"]
    assert job["requestedRecordCount"] == 8
    assert job["generatedRecordCount"] == 8
    selection = job["modelSelection"]
    assert selection["requestedModel"] == "AUTO"
    assert selection["mode"] == "Automatic"
    assert selection["selectedModel"] == job["selectedModel"]
    assert selection["selectedModel"] in condition_service.CAPABILITIES
    assert "rows=" in selection["reason"]
    assert selection["fallbackUsed"] is False

    detail_response = client.get(f"{API}/generated/{job['generatedDatasetId']}", headers=headers)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["modelSelection"]["selectedModel"] == job["selectedModel"]
    assert detail["selectedModel"] == job["selectedModel"]
    assert detail["recordCount"] == 8
    assert set(detail["availableFormats"]) == {"CSV", "XLSX", "JSON"}
    assert {"quality", "privacy", "preprocessing", "generation"}.issubset(set(detail["reportTypes"]))


def test_automatic_selection_policy_uses_dataset_signals() -> None:
    small = pd.DataFrame({"age": list(range(8)), "diagnosis": ["stable", "review"] * 4})
    small_selection = condition_service.select_automatic_model(
        {"frame": small},
        {"numericalColumns": ["age"], "categoricalColumns": ["diagnosis"]},
    )
    assert small_selection["selectedModel"] == "GaussianCopula"
    assert "rows=8" in small_selection["reason"]

    mixed = pd.DataFrame(
        {
            "age": list(range(30, 70)),
            "cholesterol": [160 + index for index in range(40)],
            "diagnosis": ["stable", "review", "acute", "observe"] * 10,
        }
    )
    mixed_selection = condition_service.select_automatic_model(
        {"frame": mixed},
        {"numericalColumns": ["age", "cholesterol"], "categoricalColumns": ["diagnosis"]},
    )
    assert mixed_selection["selectedModel"] == "CTGAN"
    assert mixed_selection["signals"]["deepLearningSuitable"] is True

    dominant = pd.DataFrame(
        {
            "age": list(range(30, 70)),
            "cholesterol": [160 + index for index in range(40)],
            "diagnosis": ["stable"] * 38 + ["rare-a", "rare-b"],
        }
    )
    dominant_selection = condition_service.select_automatic_model(
        {"frame": dominant},
        {"numericalColumns": ["age", "cholesterol"], "categoricalColumns": ["diagnosis"]},
    )
    assert dominant_selection["selectedModel"] == "TVAE"
    assert "dominant-category share" in dominant_selection["reason"]


def test_automatic_selection_does_not_silently_fallback_to_other_model(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = f"auto-no-fallback-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, FICTIONAL_CSV)
    base_class = condition_service.MODEL_CLASSES["CTGAN"]

    class FailingCTGAN(base_class):
        def fit(self, *args, **kwargs):
            raise RuntimeError("forced CTGAN training failure")

    monkeypatch.setitem(condition_service.MODEL_CLASSES, "CTGAN", FailingCTGAN)
    job = start_job(client, headers, source_id, model="AUTO")
    assert job["status"] == "Failed"
    assert job["selectedModel"] == "CTGAN"
    assert job["generatedDatasetId"] == ""
    assert "forced CTGAN training failure" in job["error"]
    selection = job["modelSelection"]
    assert selection["fallbackUsed"] is False
    assert selection["selectedModel"] == "CTGAN"
    assert len(selection["attempts"]) == 1
    assert selection["attempts"][0]["model"] == "CTGAN"
    assert selection["attempts"][0]["status"] == "Failed"
    assert "No fallback" in selection["fallbackReason"] or "no fallback" in selection["fallbackReason"].lower()


def test_automatic_model_failure_marks_job_failed_without_generated_dataset(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = f"auto-all-failed-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, FICTIONAL_CSV)

    def fail_fit(self, *args, **kwargs):
        raise RuntimeError("forced model training failure")

    for model in condition_service.MODEL_CLASSES:
        monkeypatch.setattr(condition_service.MODEL_CLASSES[model], "fit", fail_fit)

    job = start_job(client, headers, source_id, model="AUTO")
    assert job["status"] == "Failed"
    assert job["progressPercent"] < 100
    assert job["progressOperation"] == "Failed"
    assert job["generatedDatasetId"] == ""
    assert job["modelSelection"]["fallbackUsed"] is False
    assert "No fallback" in job["modelSelection"]["fallbackReason"]
    assert len(job["modelSelection"]["attempts"]) == 1
    generated_rows = db_session.scalars(
        select(SynthMedGeneratedDataset).where(SynthMedGeneratedDataset.source_dataset_id == source_id)
    ).all()
    assert generated_rows == []


def test_failed_evaluation_does_not_expose_generated_dataset(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_user(client, "failed-evaluation@example.test")
    headers = auth_headers(client, "failed-evaluation@example.test")
    source_id = upload(client, headers, FICTIONAL_CSV)

    def fail_evaluation(*args, **kwargs):
        raise RuntimeError("Evaluation failed")

    monkeypatch.setattr(generation_service, "build_quality_report", fail_evaluation)
    job = start_job(client, headers, source_id)
    assert job["status"] == "Failed"
    assert "Evaluation failed" in job["error"]
    assert job["generatedDatasetId"] == ""

    generated_rows = db_session.scalars(
        select(SynthMedGeneratedDataset).where(SynthMedGeneratedDataset.source_dataset_id == source_id)
    ).all()
    assert generated_rows == []

    listed = client.get(f"{API}/generated", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json() == []


def test_generated_dataset_delete_requires_exact_lowercase_confirmation(
    app: FastAPI, client: TestClient, db_session: Session
) -> None:
    register_user(client, "generated-delete@example.test")
    headers = auth_headers(client, "generated-delete@example.test")
    owner = db_session.scalar(select(User).where(User.email == "generated-delete@example.test"))
    assert owner is not None

    source = SynthMedSourceDataset(
        id=str(uuid4()),
        owner_id=owner.id,
        dataset_name="Delete test source",
        original_filename="source.csv",
        stored_path="sources/source.csv",
        file_format="CSV",
        file_size_bytes=10,
        checksum_sha256="0" * 64,
    )
    generated_id = str(uuid4())
    relative_path = f"generated/{generated_id}/synthetic.csv"
    generated = SynthMedGeneratedDataset(
        id=generated_id,
        owner_id=owner.id,
        source_dataset_id=source.id,
        dataset_name="Delete test synthetic",
        source_dataset_name="Delete test source",
        stored_path=relative_path,
    )
    db_session.add_all([source, generated])
    db_session.commit()

    artifact = Path(app.state.settings.synthmed_storage_dir) / relative_path
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("age\n42\n", encoding="utf-8")

    wrong = client.request(
        "DELETE", f"{API}/generated/{generated_id}", headers=headers, json={"confirmation": "Delete"}
    )
    assert wrong.status_code == 422, wrong.text
    assert artifact.exists()

    deleted = client.request(
        "DELETE", f"{API}/generated/{generated_id}", headers=headers, json={"confirmation": "delete"}
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["generatedDatasetId"] == generated_id
    assert deleted.json()["deletedFiles"] >= 1
    assert not artifact.exists()

    db_session.refresh(generated)
    assert generated.status == "Deleted"
    downloads = client.get(f"{API}/downloads", headers=headers)
    assert downloads.status_code == 200, downloads.text
    assert generated_id not in [item["id"] for item in downloads.json()["generated"]]
