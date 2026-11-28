from __future__ import annotations

from io import BytesIO
from uuid import uuid4

import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.synthmed.models import SynthMedGeneratedDataset, SynthMedGenerationJob, SynthMedSourceDataset
from app.synthmed.services import condition_service, generation_service, strict_source_aligned_service
from app.synthmed.services.storage_service import SynthMedStorageService
from tests.test_synthmed_generation import API, auth_headers, register_user, upload

STRICT_CSV = (
    b"age,gender,disease,disease_level,glucose_mg_dl,systolic_bp_mmhg,diastolic_bp_mmhg\n"
    b"25,Male,Diabetes,Mild,110,118,76\n"
    b"32,Female,Healthy,None,90,112,72\n"
    b"45,Male,Hypertension,Moderate,98,128,82\n"
    b"52,Female,Diabetes,Severe,160,135,86\n"
    b"28,Male,Healthy,None,88,110,70\n"
)

FIVE_ROW_CSV = (
    b"Age,Gender,Diagnosis,Disease_Level,BMI,Systolic_BP,Diastolic_BP,Heart_Rate\n"
    b"50,Male,Diabetes,Mild,22.1,120,80,72\n"
    b"54,Female,Hypertension,Moderate,26.4,132,85,76\n"
    b"26,Male,Asthma,Severe,24.8,118,78,80\n"
    b"42,Female,Diabetes,Moderate,29.2,140,90,84\n"
    b"37,Male,Healthy,None,21.5,112,74,68\n"
)

DETERMINISTIC_CSV = (
    b"age,gender,disease,disease_level,glucose_mg_dl,systolic_bp_mmhg,diastolic_bp_mmhg\n"
    b"50,Male,Diabetes,Mild,110,118,76\n"
    b"32,Female,Healthy,None,90,112,72\n"
    b"45,Male,Hypertension,Moderate,98,128,82\n"
    b"52,Female,Diabetes,Severe,160,135,86\n"
    b"28,Male,Healthy,None,88,110,70\n"
    b"61,Female,Hypertension,Mild,104,132,84\n"
    b"39,Male,Diabetes,Moderate,126,124,78\n"
    b"47,Female,Healthy,None,94,116,74\n"
    b"33,Male,Hypertension,Severe,138,142,92\n"
    b"56,Female,Diabetes,Mild,118,122,80\n"
    b"24,Male,Healthy,None,86,108,68\n"
    b"42,Female,Hypertension,Moderate,132,130,84\n"
    b"58,Male,Diabetes,Severe,154,138,88\n"
    b"29,Female,Healthy,None,92,114,72\n"
    b"36,Male,Hypertension,Mild,102,126,80\n"
    b"63,Female,Diabetes,Moderate,148,136,86\n"
    b"31,Male,Healthy,None,84,110,70\n"
    b"49,Female,Hypertension,Severe,144,144,94\n"
    b"27,Male,Diabetes,Mild,96,118,76\n"
    b"54,Female,Healthy,None,88,120,78\n"
)

COLUMNS = [
    "age",
    "gender",
    "disease",
    "disease_level",
    "glucose_mg_dl",
    "systolic_bp_mmhg",
    "diastolic_bp_mmhg",
]
NUMERIC_TOLERANCES = {"glucose_mg_dl": 5.0, "systolic_bp_mmhg": 5.0, "diastolic_bp_mmhg": 5.0}


def _source() -> pd.DataFrame:
    return pd.read_csv(BytesIO(STRICT_CSV))


def _payload(source_id: str, **overrides) -> dict:
    payload = {
        "sourceDatasetId": source_id,
        "datasetName": "Strict preserved synthetic",
        "model": "GaussianCopula",
        "generationStrategy": "StrictSourceAligned",
        "selectedColumns": COLUMNS,
        "categoricalColumns": ["gender", "disease", "disease_level"],
        "numericalColumns": ["age", "glucose_mg_dl", "systolic_bp_mmhg", "diastolic_bp_mmhg"],
        "identifierColumns": [],
        "seed": 7,
        "epochs": 1,
        "batchSize": 20,
        "recordCount": 5,
        "preserveMissingness": True,
        "sourcePreservingMode": True,
        "ageToleranceYears": 0,
        "numericTolerances": NUMERIC_TOLERANCES,
        "maxSamplingAttempts": 1,
    }
    payload.update(overrides)
    return payload


def _start(client: TestClient, headers: dict[str, str], source_id: str, **overrides) -> dict:
    response = client.post(f"{API}/generation/start", headers=headers, json=_payload(source_id, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def strict_source(client: TestClient):
    email = f"strict-preserve-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, STRICT_CSV, name="strict-preserve.csv")
    return headers, source_id


def _generated_frame(app, db_session: Session, generated_id: str) -> pd.DataFrame:
    generated = db_session.get(SynthMedGeneratedDataset, generated_id)
    assert generated is not None
    path = SynthMedStorageService(app.state.settings).resolve_generated(generated.stored_path)
    return pd.read_csv(path)


def _preservation_report(client: TestClient, headers: dict[str, str], generated_id: str) -> dict:
    response = client.get(
        f"{API}/generated/{generated_id}/reports/preservation/download", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assert_record_alignment(source: pd.DataFrame, generated: pd.DataFrame) -> None:
    assert list(generated.columns) == list(source.columns)
    assert generated["gender"].tolist() == source["gender"].tolist()
    assert generated["disease"].tolist() == source["disease"].tolist()
    assert generated["disease_level"].tolist() == source["disease_level"].tolist()
    assert generated["age"].astype(int).tolist() == source["age"].astype(int).tolist()
    for column, tolerance in NUMERIC_TOLERANCES.items():
        delta = (pd.to_numeric(generated[column]) - pd.to_numeric(source[column])).abs()
        assert delta.le(tolerance).all()


def test_strict_mode_preserves_source_row_order_and_record_values(
    app, client: TestClient, db_session: Session, strict_source
):
    headers, source_id = strict_source
    job = _start(client, headers, source_id)
    assert job["status"] == "Completed", job["error"]
    assert job["validationStatus"] == "Passed"

    generated = _generated_frame(app, db_session, job["generatedDatasetId"])
    _assert_record_alignment(_source(), generated)

    report = _preservation_report(client, headers, job["generatedDatasetId"])
    assert report["strict"] is True
    assert report["status"] == "Passed"
    assert report["sourceRecordCount"] == 5
    assert report["generatedRecordCount"] == 5
    assert report["genderMismatchCount"] == 0
    assert report["ageViolationCount"] == 0
    assert report["diseaseMismatchCount"] == 0
    assert report["diseaseLevelMismatchCount"] == 0
    assert report["numericViolationCount"] == 0
    assert report["missingRecordCount"] == 0
    assert report["extraRecordCount"] == 0
    assert report["rowOrderMismatchCount"] == 0
    assert report["ageWithinTolerance"]["percentage"] == 100.0


def test_strict_mode_rejects_record_count_mismatch_instead_of_repeating_or_truncating(
    client: TestClient, strict_source
):
    headers, source_id = strict_source
    response = client.post(
        f"{API}/generation/start", headers=headers, json=_payload(source_id, recordCount=8)
    )

    assert response.status_code == 422, response.text
    assert "requires recordCount to equal the eligible source row count (5)" in response.json()["detail"]


def test_strict_conditional_mode_keeps_matching_source_rows_in_order(
    app, client: TestClient, db_session: Session, strict_source
):
    headers, source_id = strict_source
    job = _start(
        client,
        headers,
        source_id,
        generationMode="Conditional",
        conditions=[{"column": "gender", "operator": "eq", "value": "Male", "numRows": 3}],
        recordCount=3,
    )
    assert job["status"] == "Completed", job["error"]

    generated = _generated_frame(app, db_session, job["generatedDatasetId"])
    expected = _source().loc[lambda frame: frame["gender"] == "Male"].reset_index(drop=True)
    _assert_record_alignment(expected, generated)


def test_strict_mode_rejects_invalid_model_values_without_clipping(
    app, client: TestClient, db_session: Session, strict_source, monkeypatch
):
    headers, source_id = strict_source
    base = condition_service.MODEL_CLASSES["GaussianCopula"]

    class BadSampler(base):
        def sample(self, *args, **kwargs):
            frame = super().sample(*args, **kwargs)
            if isinstance(frame, dict):
                frame = frame.get("synthmed_data", next(iter(frame.values())))
                result = frame.copy()
                result["age"] = 120
                result["glucose_mg_dl"] = 9999
                result["systolic_bp_mmhg"] = 999
                result["diastolic_bp_mmhg"] = 999
                out = frame
                if isinstance(out, dict):
                    key = "synthmed_data" if "synthmed_data" in out else next(iter(out))
                    out[key] = result
                else:
                    out = result
                return out
            out = frame.copy()
            out["age"] = 120
            out["glucose_mg_dl"] = 9999
            out["systolic_bp_mmhg"] = 999
            out["diastolic_bp_mmhg"] = 999
            return out

    monkeypatch.setitem(condition_service.MODEL_CLASSES, "GaussianCopula", BadSampler)
    job = _start(client, headers, source_id)
    assert job["status"] == "Completed", job["error"]

    generated = _generated_frame(app, db_session, job["generatedDatasetId"])
    _assert_record_alignment(_source(), generated)

    report = _preservation_report(client, headers, job["generatedDatasetId"])
    assert report["strict"] is True
    assert report["restoredValueCount"] == 0
    assert report["status"] == "Passed"


def test_strict_mode_preview_download_export_and_report_have_no_internal_row_indices(
    app, client: TestClient, db_session: Session, strict_source
):
    headers, source_id = strict_source
    job = _start(client, headers, source_id)
    generated_id = job["generatedDatasetId"]

    preview = client.get(f"{API}/generated/{generated_id}/preview", headers=headers, params={"pageSize": 100})
    assert preview.status_code == 200, preview.text
    preview_payload = preview.json()
    assert "sourceRowIndex" not in preview_payload["columns"]
    assert "anchorCount" not in str(preview_payload["rows"])

    for file_format in ("CSV", "XLSX", "JSON"):
        download = client.get(
            f"{API}/generated/{generated_id}/download", headers=headers, params={"file_format": file_format}
        )
        assert download.status_code == 200, download.text
        assert b"sourcerowindex" not in download.content.lower()
        assert b"anchorcount" not in download.content.lower()

    for export_format in ("CSV", "XLSX", "JSON"):
        exported = client.post(
            f"{API}/generated/{generated_id}/export", headers=headers, json={"format": export_format}
        )
        assert exported.status_code in {200, 201}, exported.text

    report = _preservation_report(client, headers, generated_id)
    assert "sourceRowIndex" not in report
    assert "rows" not in report
    assert "anchors" not in report


def test_distribution_mode_is_not_subject_to_strict_record_alignment(
    app, client: TestClient, db_session: Session, strict_source
):
    headers, source_id = strict_source
    job = _start(client, headers, source_id, generationStrategy="DistributionBased", sourcePreservingMode=False)
    assert job["status"] == "Completed", job["error"]

    report = _preservation_report(client, headers, job["generatedDatasetId"])
    assert report["enabled"] is False
    assert report["strict"] is False
    assert "recordLevelValidation" not in report


def test_strict_first_row_male_age_50_anchor_is_preserved(
    app, client: TestClient, db_session: Session
):
    register_user(client, "strict-anchor@example.test")
    headers = auth_headers(client, "strict-anchor@example.test")
    source_id = upload(client, headers, DETERMINISTIC_CSV, name="strict-anchor.csv")

    job = _start(
        client,
        headers,
        source_id,
        recordCount=20,
        generationStrategy="StrictSourceAligned",
    )
    assert job["status"] == "Completed", job["error"]

    generated = _generated_frame(app, db_session, job["generatedDatasetId"])
    source = pd.read_csv(BytesIO(DETERMINISTIC_CSV))
    assert len(generated) == 20
    assert generated["gender"].iloc[0] == "Male"
    assert generated["age"].iloc[0] == 50
    _assert_record_alignment(source, generated)

    report = _preservation_report(client, headers, job["generatedDatasetId"])
    assert report["sourceRecordCount"] == 20
    assert report["generatedRecordCount"] == 20
    assert report["genderMismatchCount"] == 0
    assert report["ageViolationCount"] == 0
    assert report["rowOrderMismatchCount"] == 0


def test_source_identity_is_recorded_verified_and_exposed(
    app, client: TestClient, db_session: Session
):
    email = f"strict-identity-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, DETERMINISTIC_CSV, name="strict-identity.csv")

    job = _start(client, headers, source_id, recordCount=20, generationStrategy="StrictSourceAligned")
    assert job["status"] == "Completed", job["error"]

    identity = job["sourceIdentity"]
    assert identity["verified"] is True
    assert identity["sourceDatasetId"] == source_id
    assert identity["sourceVersionId"]
    assert identity["originalFilename"] == "strict-identity.csv"
    assert identity["recordCount"] == 20
    assert identity["columnCount"] == len(COLUMNS)
    assert identity["columns"] == COLUMNS
    assert identity["firstRow"]["gender"]["value"] == "Male"
    assert identity["firstRow"]["age"]["value"] == 50
    assert identity["generationStrategy"] == "StrictSourceAligned"

    detail = client.get(f"{API}/generated/{job['generatedDatasetId']}", headers=headers)
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["sourceIdentity"]["sourceDatasetId"] == source_id
    assert payload["sourceIdentity"]["firstRow"]["age"]["value"] == 50
    assert payload["artifactVerification"]["status"] == "Passed"
    assert payload["artifactVerification"]["storedPath"].startswith(
        f"generated/{job['generatedDatasetId']}/"
    )
    assert payload["artifactVerification"]["firstRowVerified"]["passed"] is True

    source = db_session.get(SynthMedSourceDataset, source_id)
    assert source is not None
    assert source.checksum_sha256 == identity["checksumSha256"]


def test_source_identity_mismatch_rejects_generation_before_job_creation(
    app, client: TestClient, db_session: Session
):
    email = f"strict-identity-mismatch-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, DETERMINISTIC_CSV, name="strict-identity-mismatch.csv")

    source = db_session.get(SynthMedSourceDataset, source_id)
    assert source is not None
    path = SynthMedStorageService(app.state.settings).resolve_source(source.stored_path)
    path.write_bytes(b"age,gender\n18,Female\n")

    response = client.post(f"{API}/generation/start", headers=headers, json=_payload(source_id, recordCount=20))
    assert response.status_code == 409, response.text
    assert "checksum" in response.json()["detail"].lower()
    statement = select(SynthMedGenerationJob).where(SynthMedGenerationJob.source_dataset_id == source_id)
    jobs = list(db_session.scalars(statement))
    assert jobs == []


def test_persisted_artifact_mismatch_fails_generation(app, client: TestClient, monkeypatch):
    email = f"strict-artifact-mismatch-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, STRICT_CSV, name="strict-artifact-mismatch.csv")

    original_save = SynthMedStorageService.save_generated

    def corrupt_csv(self, dataset_id, filename, content):
        path, relative = original_save(self, dataset_id, filename, content)
        if filename == "synthetic_data.csv":
            header = STRICT_CSV.split(b"\n", 1)[0]
            path.write_bytes(header + b"\n18,Female,Healthy,None,90,112,72\n")
        return path, relative

    monkeypatch.setattr(SynthMedStorageService, "save_generated", corrupt_csv)
    job = _start(client, headers, source_id)

    assert job["status"] == "Failed"
    assert "Persisted strict artifact failed verification" in job["error"]
    assert "First source row alignment failed" in job["error"]


def test_preview_and_download_read_the_verified_persisted_artifact(
    app, client: TestClient, db_session: Session
):
    email = f"strict-artifact-parity-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, DETERMINISTIC_CSV, name="strict-artifact-parity.csv")

    job = _start(client, headers, source_id, recordCount=20, generationStrategy="StrictSourceAligned")
    generated_id = job["generatedDatasetId"]
    stored = _generated_frame(app, db_session, generated_id)

    preview = client.get(f"{API}/generated/{generated_id}/preview", headers=headers, params={"pageSize": 100})
    assert preview.status_code == 200, preview.text
    preview_rows = pd.DataFrame(preview.json()["rows"])
    assert preview_rows.equals(stored)

    download = client.get(
        f"{API}/generated/{generated_id}/download", headers=headers, params={"file_format": "CSV"}
    )
    assert download.status_code == 200, download.text
    downloaded = pd.read_csv(BytesIO(download.content))
    assert downloaded.equals(stored)
    assert downloaded["gender"].iloc[0] == "Male"
    assert downloaded["age"].iloc[0] == 50


def test_requested_strategy_defaults_to_medical_perturbation_and_rejects_invalid() -> None:
    default_config: dict = {"sourcePreservingMode": True}
    assert strict_source_aligned_service.validate_requested_strategy(default_config) == "StrictSourceAligned"
    assert default_config["generationStrategy"] == "StrictSourceAligned"

    with pytest.raises(HTTPException) as invalid:
        strict_source_aligned_service.validate_requested_strategy(
            {"generationStrategy": "CTGAN", "sourcePreservingMode": True}
        )
    assert invalid.value.status_code == 422
    assert "Invalid generationStrategy" in str(invalid.value.detail)

    with pytest.raises(HTTPException) as conflict:
        strict_source_aligned_service.validate_requested_strategy(
            {"generationStrategy": "DistributionBased", "sourcePreservingMode": True}
        )
    assert "requires generationStrategy StrictSourceAligned (Medical Numerical Perturbation)" in str(
        conflict.value.detail
    )

    strict_config = {"generationStrategy": "StrictSourceAligned", "sourcePreservingMode": False}
    assert strict_source_aligned_service.validate_requested_strategy(strict_config) == "StrictSourceAligned"
    assert strict_config["sourcePreservingMode"] is True

    distribution_config = {"generationStrategy": "DistributionBased", "sourcePreservingMode": False}
    assert strict_source_aligned_service.validate_requested_strategy(distribution_config) == "DistributionBased"
    assert distribution_config["sourcePreservingMode"] is False


def test_generation_start_defaults_to_medical_perturbation_and_rejects_invalid(client: TestClient) -> None:
    email = f"strict-strategy-validation-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, STRICT_CSV, name="strict-strategy-validation.csv")

    missing_payload = _payload(source_id)
    missing_payload.pop("generationStrategy")
    missing = client.post(f"{API}/generation/start", headers=headers, json=missing_payload)
    assert missing.status_code == 201, missing.text
    assert missing.json()["generationStrategy"] == "StrictSourceAligned"
    assert missing.json()["selectedModel"] == strict_source_aligned_service.ENGINE_ID
    assert missing.json()["status"] == "Completed", missing.json()["error"]

    invalid_payload = _payload(source_id, generationStrategy="CTGAN")
    invalid = client.post(f"{API}/generation/start", headers=headers, json=invalid_payload)
    assert invalid.status_code == 422, invalid.text
    assert "Invalid generationStrategy" in invalid.json()["detail"]


def test_reported_synthetic_one_rows_are_rejected_by_persisted_verification() -> None:
    source = pd.DataFrame(
        {
            "Age": [50, 54, 26, 42, 37],
            "Gender": ["Male", "Female", "Male", "Female", "Male"],
        }
    )
    reported_output = pd.DataFrame(
        {
            "Age": [61, 50, 23, 52, 55],
            "Gender": ["Female", "Female", "Male", "Female", "Female"],
        }
    )
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "ageToleranceYears": 0,
        "protectedAttributes": ["Gender"],
    }

    result = strict_source_aligned_service.verify_persisted(
        source=source,
        output=reported_output,
        config=config,
        approved_columns=["Age", "Gender"],
        positions=[0, 1, 2, 3, 4],
    )

    assert result["passed"] is False
    assert result["status"] == "Failed"
    assert result["genderMismatchCount"] == 2
    assert result["ageViolationCount"] == 5
    assert result["firstRowVerification"]["checked"] is True
    assert result["firstRowVerification"]["passed"] is False
    assert result["firstRowVerification"]["sourceGender"] == "Male"
    assert result["firstRowVerification"]["generatedGender"] == "Female"
    assert result["firstRowVerification"]["sourceAge"] == 50
    assert result["firstRowVerification"]["generatedAge"] == 61
    assert result["firstRowVerification"]["expectedAgeRange"] == [50.0, 50.0]
    failures = " ".join(str(item) for item in result["failures"])
    assert "2 gender value(s) do not match their source row" in failures
    assert "5 generated age(s) differ from the source age" in failures
    assert "First source row alignment failed" in failures

    valid_output = source.copy()
    valid = strict_source_aligned_service.verify_persisted(
        source=source,
        output=valid_output,
        config=config,
        approved_columns=["Age", "Gender"],
        positions=[0, 1, 2, 3, 4],
    )
    assert valid["passed"] is True
    assert valid["rowOrderMismatchCount"] == 0
    assert valid["firstRowVerification"]["passed"] is True


def test_five_row_strict_request_preserves_identity_and_varifies_numeric_values(
    app, client: TestClient, db_session: Session
):
    email = f"strict-five-row-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, FIVE_ROW_CSV, name="five-row-strict.csv")
    columns = [
        "Age",
        "Gender",
        "Diagnosis",
        "Disease_Level",
        "BMI",
        "Systolic_BP",
        "Diastolic_BP",
        "Heart_Rate",
    ]
    categorical = ["Gender", "Diagnosis", "Disease_Level"]
    numeric = ["BMI", "Systolic_BP", "Diastolic_BP", "Heart_Rate"]
    tolerances = {column: 5.0 for column in numeric}
    tolerances["BMI"] = 0.5

    job = _start(
        client,
        headers,
        source_id,
        datasetName="Five row strict synthetic",
        selectedColumns=columns,
        categoricalColumns=categorical,
        numericalColumns=["Age", *numeric],
        identifierColumns=[],
        protectedAttributes=categorical,
        numericTolerances=tolerances,
        recordCount=5,
        seed=42,
        maxSamplingAttempts=10,
    )
    assert job["status"] == "Completed", job["error"]
    assert job["validationStatus"] == "Passed"
    assert job["selectedModel"] == strict_source_aligned_service.ENGINE_ID
    assert job["modelSelection"]["selectedModel"] == strict_source_aligned_service.ENGINE_ID
    assert job["modelSelection"]["requestedModel"] == strict_source_aligned_service.ENGINE_ID
    assert job["modelSelection"]["fallbackUsed"] is False

    generated_id = job["generatedDatasetId"]
    generated = _generated_frame(app, db_session, generated_id)
    source = pd.read_csv(BytesIO(FIVE_ROW_CSV))
    assert list(generated.columns) == columns
    assert len(generated) == len(source) == 5
    assert generated["Age"].tolist() == source["Age"].tolist()
    for column in categorical:
        assert generated[column].tolist() == source[column].tolist()
    for column in numeric:
        delta = (pd.to_numeric(generated[column]) - pd.to_numeric(source[column])).round(6)
        assert delta.abs().le(tolerances[column] + 1e-9).all()
        assert delta.nunique() > 1
        assert (delta != 0).any()

    report = _preservation_report(client, headers, generated_id)
    assert report["strict"] is True
    assert report["status"] == "Passed"
    assert report["ageViolationCount"] == 0
    assert report["protectedCategoricalMismatchCount"] == 0
    assert report["rowOrderMismatchCount"] == 0
    assert report["uniformPerturbationColumns"] == []
    assert report["ageWithinTolerance"]["toleranceYears"] == 0
    assert report["ageWithinTolerance"]["percentage"] == 100.0

    detail_response = client.get(f"{API}/generated/{generated_id}", headers=headers)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["selectedModel"] == strict_source_aligned_service.ENGINE_ID
    assert detail["modelSelection"]["selectedModel"] == strict_source_aligned_service.ENGINE_ID
    assert detail["trainingConfig"]["samplingStrategy"] == strict_source_aligned_service.ENGINE_LABEL
    for label in ("CTGAN", "TVAE", "GaussianCopula"):
        assert label not in str(detail["modelSelection"])
        assert label not in str(report)

    preview = client.get(
        f"{API}/generated/{generated_id}/preview", headers=headers, params={"pageSize": 100}
    )
    assert preview.status_code == 200, preview.text
    assert pd.DataFrame(preview.json()["rows"]).equals(generated)
    download = client.get(
        f"{API}/generated/{generated_id}/download", headers=headers, params={"file_format": "CSV"}
    )
    assert download.status_code == 200, download.text
    assert pd.read_csv(BytesIO(download.content)).equals(generated)


def test_reordered_rows_are_rejected_by_persisted_verification() -> None:
    source = pd.DataFrame(
        {
            "Age": [45, 52, 38],
            "Gender": ["Male", "Female", "Male"],
            "Diagnosis": ["Diabetes", "Hypertension", "Asthma"],
        }
    )
    reordered = source.iloc[[1, 0, 2]].reset_index(drop=True)
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "protectedAttributes": ["Gender", "Diagnosis"],
    }

    result = strict_source_aligned_service.verify_persisted(
        source=source,
        output=reordered,
        config=config,
        approved_columns=list(source.columns),
        positions=[0, 1, 2],
    )

    assert result["passed"] is False
    assert result["status"] == "Failed"
    assert result["rowOrderMismatchCount"] > 0
    assert result["ageViolationCount"] == 2
    assert result["genderMismatchCount"] == 2
    assert result["firstRowVerification"]["passed"] is False
    failures = " ".join(str(item) for item in result["failures"])
    assert "do not match their source row" in failures
    assert "generated age(s) differ from the source age" in failures


def test_invalid_bmi_consistency_is_rejected() -> None:
    source = pd.DataFrame(
        {"Gender": ["Male"], "Height_cm": [170.0], "Weight_kg": [70.0], "BMI": [24.2]}
    )
    inconsistent = pd.DataFrame(
        {"Gender": ["Male"], "Height_cm": [172.0], "Weight_kg": [71.0], "BMI": [24.2]}
    )
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 5.0,
    }

    result = strict_source_aligned_service.verify_persisted(
        source=source,
        output=inconsistent,
        config=config,
        approved_columns=list(source.columns),
        positions=[0],
    )

    assert result["passed"] is False
    assert result["status"] == "Failed"
    assert result["bmiConsistencyViolations"] == 1
    failures = " ".join(str(item) for item in result["failures"])
    assert "BMI value(s) are inconsistent" in failures


def _direct_source(csv: bytes) -> pd.DataFrame:
    return pd.read_csv(BytesIO(csv))


def _direct_config(**overrides) -> dict:
    config = {
        "generationStrategy": "StrictSourceAligned",
        "sourcePreservingMode": True,
        "numericTolerance": 5.0,
        "maxSamplingAttempts": 2,
        "seed": 3,
    }
    config.update(overrides)
    return config


def test_inconsistent_source_bmi_is_preserved_without_rejection() -> None:
    source = _direct_source(
        b"Age,Gender,Height_cm,Weight_kg,BMI\n"
        b"50,Male,170,70,25.0\n"
        b"54,Female,165,60,24.0\n"
    )

    result = strict_source_aligned_service.generate(
        source, config=_direct_config(), approved_columns=list(source.columns)
    )

    assert result.validation["passed"] is True
    assert result.frame["Height_cm"].tolist() == source["Height_cm"].tolist()
    assert result.frame["Weight_kg"].tolist() == source["Weight_kg"].tolist()
    assert result.frame["BMI"].tolist() == source["BMI"].tolist()
    assert result.validation["bmiConsistency"]["generatedViolations"] == 0


def test_out_of_envelope_source_values_are_preserved_without_rejection() -> None:
    source = _direct_source(
        b"Age,Gender,SpO2,Body_Temperature\n"
        b"50,Male,101,46.0\n"
        b"54,Female,99,37.0\n"
    )

    result = strict_source_aligned_service.generate(
        source, config=_direct_config(), approved_columns=list(source.columns)
    )

    assert result.validation["passed"] is True
    assert result.frame["SpO2"].iloc[0] == 101
    assert result.frame["Body_Temperature"].iloc[0] == 46.0
    assert result.frame["SpO2"].between(50, 100).iloc[1:].all()
    assert result.frame["Body_Temperature"].between(30, 45).iloc[1:].all()


def test_generation_endpoint_accepts_out_of_envelope_source_values(client: TestClient) -> None:
    email = f"strict-imperfect-source-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    csv = (
        b"age,gender,disease,disease_level,glucose_mg_dl,systolic_bp_mmhg,diastolic_bp_mmhg\n"
        b"25,Male,Diabetes,Mild,900,310,76\n"
        b"32,Female,Healthy,None,90,112,72\n"
        b"45,Male,Hypertension,Moderate,98,128,82\n"
        b"52,Female,Diabetes,Severe,160,135,86\n"
        b"28,Male,Healthy,None,88,110,70\n"
    )
    source_id = upload(client, headers, csv, name="strict-imperfect-source.csv")

    job = _start(client, headers, source_id)

    assert job["status"] == "Completed", job["error"]
    assert job["selectedModel"] == strict_source_aligned_service.ENGINE_ID
    assert job["validationStatus"] == "Passed"


def test_strict_generation_never_invokes_distribution_sampling(
    client: TestClient, monkeypatch
) -> None:
    def forbidden(*args, **kwargs):
        raise AssertionError("Strict generation called a distribution sampling path")

    monkeypatch.setattr(generation_service, "_sample_batch", forbidden)
    monkeypatch.setattr(generation_service, "_train_and_generate_model", forbidden)

    email = f"strict-no-sampling-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, STRICT_CSV, name="strict-no-sampling.csv")

    job = _start(client, headers, source_id)

    assert job["status"] == "Completed", job["error"]
    assert job["selectedModel"] == strict_source_aligned_service.ENGINE_ID


def test_json_artifact_mismatch_fails_generation(client: TestClient, monkeypatch) -> None:
    email = f"strict-json-artifact-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, STRICT_CSV, name="strict-json-artifact.csv")

    original_save = SynthMedStorageService.save_generated

    def corrupt_json(self, dataset_id, filename, content):
        path, relative = original_save(self, dataset_id, filename, content)
        if filename == "synthetic_data.json":
            bad = pd.DataFrame(
                [
                    {
                        "age": 18,
                        "gender": "Female",
                        "disease": "Healthy",
                        "disease_level": "None",
                        "glucose_mg_dl": 90,
                        "systolic_bp_mmhg": 112,
                        "diastolic_bp_mmhg": 72,
                    }
                ]
            )
            bad.to_json(path, orient="records")
        return path, relative

    monkeypatch.setattr(SynthMedStorageService, "save_generated", corrupt_json)
    job = _start(client, headers, source_id)

    assert job["status"] == "Failed"
    assert "Persisted strict artifact failed verification for JSON" in job["error"]


def test_repository_upload_preserves_strict_lineage(
    client: TestClient, db_session: Session
) -> None:
    email = f"strict-lineage-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, STRICT_CSV, name="strict-lineage.csv")
    job = _start(client, headers, source_id)
    generated_id = job["generatedDatasetId"]
    generated = db_session.get(SynthMedGeneratedDataset, generated_id)
    assert generated is not None

    response = client.post(
        f"{API}/generated/{generated_id}/register-in-repository",
        headers=headers,
        json={
            "title": "Strict perturbation lineage cohort",
            "description": "Verified source-aligned synthetic cohort",
            "domain": "Clinical Research",
            "ethicsApproved": True,
        },
    )
    assert response.status_code == 201, response.text
    dataset = response.json()["dataset"]
    assert dataset["origin"] == "Synthetic"
    assert dataset["sourceGeneratedDatasetId"] == generated_id
    assert dataset["checksum"] == generated.checksum_sha256

    detail = client.get(f"/api/v1/datasets/{dataset['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["sourceGeneratedDatasetId"] == generated_id


@pytest.mark.parametrize("model", ["CTGAN", "TVAE", "GaussianCopula"])
def test_distribution_models_remain_functional(client: TestClient, model: str) -> None:
    email = f"distribution-{model.lower()}-{uuid4().hex}@example.test"
    register_user(client, email)
    headers = auth_headers(client, email)
    source_id = upload(client, headers, STRICT_CSV, name=f"distribution-{model.lower()}.csv")

    job = _start(
        client,
        headers,
        source_id,
        model=model,
        generationStrategy="DistributionBased",
        sourcePreservingMode=False,
        recordCount=5,
        seed=7,
        epochs=1,
        batchSize=20,
    )
    assert job["status"] == "Completed", job["error"]
    assert job["selectedModel"] == model

    detail = client.get(f"{API}/generated/{job['generatedDatasetId']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["selectedModel"] == model
    assert detail.json()["recordCount"] == 5
