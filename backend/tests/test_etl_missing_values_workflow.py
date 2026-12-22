"""Researcher-controlled missing-value analysis, handling, audit and comparison.

All fixtures below are synthetic. No development or real dataset is uploaded or modified.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.etl.missing_values import (
    DEFAULT_TOKENS,
    MissingValueConfig,
    analyse_missing_values,
    apply_missing_values,
    preview_missing_values,
)
from tests.test_etl_governance import approve_and_prepare, contributor_headers, upload

MISSING_WORKFLOW_CSV = (
    "participant_id,age,sex,weight_kg,notes\n"
    "P001,34,f,70.0,ok\n"
    "P002,?,NA,,follow-up\n"
    "P003,41,,68.5,?\n"
    "P004,n/a,m,None,n.a.\n"
    "P005,29,f,, \n"
)


def _prepare(client: TestClient, headers: dict[str, str], content: str = MISSING_WORKFLOW_CSV):
    created = upload(client, headers, content, "Synthetic missing-value cohort")
    job_id = created["jobId"]
    approve_and_prepare(client, headers, job_id)
    return job_id


def _raw_path(client: TestClient, db_session: Session, job_id: str) -> Path:
    from app.models.etl import ETLJob
    from app.services.storage_service import StorageService

    job = db_session.get(ETLJob, job_id)
    assert job is not None and job.dataset_version is not None
    storage = StorageService(client.app.state.settings)
    return Path(storage.resolve(job.dataset_version.raw_file_path, kind="raw"))


def test_dynamic_analysis_and_default_normalisation_preserve_everything(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "missing-default@example.org")
    job_id = _prepare(client, headers)
    raw_path = _raw_path(client, db_session, job_id)
    original_bytes = raw_path.read_bytes()
    original_checksum = hashlib.sha256(original_bytes).hexdigest()

    response = client.get(f"/api/v1/etl/jobs/{job_id}/missing-values", headers=headers)
    assert response.status_code == 200, response.text
    workflow = response.json()
    analysis = workflow["analysis"]
    assert analysis["totalRecords"] == 5
    assert analysis["totalColumns"] == 5
    assert analysis["totalMissingValues"] == 10
    assert analysis["originalEmptyCells"] == 3
    assert analysis["originalWhitespaceCells"] == 1
    assert analysis["normalisedMarkers"] == 10
    assert analysis["nativeMissingValues"] == 0
    assert analysis["normalisedMarkers"] + analysis["nativeMissingValues"] == analysis["totalMissingValues"]
    assert set(workflow["defaultTokens"]) == set(DEFAULT_TOKENS)
    assert workflow["config"]["strategy"] == "preserve"
    assert workflow["config"]["approvalRequired"] is False
    by_column = {item["column"]: item for item in analysis["columns"]}
    assert by_column["age"]["missing"] == 2
    assert by_column["age"]["missingPercentage"] == 40.0
    assert by_column["sex"]["originalEmptyCells"] == 1
    assert by_column["sex"]["recognizedMarkers"] == ["NA"]
    assert by_column["weight_kg"]["recognizedMarkers"] == ["None"]
    assert by_column["participant_id"]["missing"] == 0
    assert workflow["normalisation"]["cellsStandardised"] == 10
    assert workflow["normalisation"]["nativeMissingPreserved"] == 0

    preview = client.post(
        f"/api/v1/etl/jobs/{job_id}/missing-values/preview", headers=headers, json={}
    )
    assert preview.status_code == 200, preview.text
    summary = preview.json()["summary"]
    assert summary["originalMissing"] == 10
    assert summary["normalisedMarkers"] == 10
    assert summary["afterNormalisationMissing"] == 10
    assert summary["imputedCells"] == 0
    assert summary["deletedMissing"] == 0
    assert summary["remainingMissing"] == 10

    run = client.post(
        f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"}
    )
    assert run.status_code == 200, run.text
    assert raw_path.read_bytes() == original_bytes
    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == original_checksum
    comparison = client.get(
        f"/api/v1/etl/jobs/{job_id}/reports/comparison", headers=headers
    ).json()
    missing = comparison["missingValues"]
    assert missing["originalTotal"] == 10
    assert missing["markersStandardised"] == 10
    assert missing["afterNormalisationTotal"] == 10
    assert missing["imputedTotal"] == 0
    assert missing["deletedMissingTotal"] == 0
    assert missing["processedTotal"] == 10
    assert missing["originalEmptyCells"] == 3
    assert missing["strategy"] == "preserve"
    assert "not imputation" in missing["policy"]
    assert "explicit researcher approval" in missing["policy"]
    full_report = client.get(f"/api/v1/etl/jobs/{job_id}/report", headers=headers).json()
    assert "set to zero, imputed, or deleted" in full_report["reports"]["missingValueReport"]["policy"]


def test_approval_gate_and_imputation_with_indicators_and_audit(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "missing-impute@example.org")
    job_id = _prepare(client, headers)
    raw_checksum = hashlib.sha256(_raw_path(client, db_session, job_id).read_bytes()).hexdigest()

    config = {
        "strategy": "impute",
        "numericImputation": "mean",
        "categoricalImputation": "mode",
        "columnImputations": {"weight_kg": {"method": "median"}},
        "indicatorColumns": True,
        "approvalNote": "Synthetic biostatistics review",
    }
    preview = client.post(
        f"/api/v1/etl/jobs/{job_id}/missing-values/preview", headers=headers, json=config
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["canApply"] is False
    assert body["summary"]["approvalRequired"] is True
    assert body["summary"]["approvalObtained"] is False
    assert body["summary"]["imputedCells"] == 10
    assert body["summary"]["remainingMissing"] == 0
    assert "Explicit researcher approval" in " ".join(body["blockingIssues"])

    # Client-forged identity must never be accepted without an explicit approval confirmation.
    forged = client.post(
        f"/api/v1/etl/jobs/{job_id}/run",
        headers=headers,
        json={"task": "Synthetic classification", "missingValues": {**config, "approvedBy": "someone@example.org"}},
    )
    assert forged.status_code == 422, forged.text

    approved = client.post(
        f"/api/v1/etl/jobs/{job_id}/missing-values/approve",
        headers=headers,
        json={**config, "approved": True},
    )
    assert approved.status_code == 200, approved.text
    approval_body = approved.json()
    assert approval_body["approvalRecorded"] is True
    assert approval_body["config"]["approvedBy"] == "missing-impute@example.org"
    assert approval_body["config"]["approvedAt"]
    assert approval_body["canApply"] is True

    run = client.post(
        f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"}
    )
    assert run.status_code == 200, run.text
    assert hashlib.sha256(_raw_path(client, db_session, job_id).read_bytes()).hexdigest() == raw_checksum

    comparison = client.get(
        f"/api/v1/etl/jobs/{job_id}/reports/comparison", headers=headers
    ).json()
    missing = comparison["missingValues"]
    assert missing["strategy"] == "impute"
    assert missing["approval"]["obtained"] is True
    assert missing["approval"]["approvedBy"] == "missing-impute@example.org"

    assert missing["originalTotal"] == 10
    assert missing["afterNormalisationTotal"] == 10
    assert missing["imputedTotal"] == 10
    assert missing["processedTotal"] == 0
    assert missing["remainingMissing"] == 0
    assert set(missing["indicatorColumns"]) == {
        "age_missing_indicator",
        "sex_missing_indicator",
        "weight_kg_missing_indicator",
        "notes_missing_indicator",
    }
    log = {item["column"]: item for item in missing["imputationLog"]}
    assert log["age"]["method"] == "mean"
    assert log["age"]["value"] == 34.6666666667
    assert log["age"]["statisticalSummary"]["statistic"] == "mean"
    assert log["weight_kg"]["method"] == "median"
    assert log["weight_kg"]["value"] == 69.25
    assert log["sex"]["method"] == "mode"
    assert log["sex"]["value"] == "f"
    assert log["notes"]["method"] == "mode"
    for entry in log.values():
        assert entry["imputedCount"] == entry["originalMissingCount"]
        assert entry["approvalObtained"] is True
        assert entry["approvalRequired"] is True
        assert entry["executionStatus"] == "completed"
        assert entry["timestamp"]
        assert entry["statisticalSummary"]["method"] == entry["method"]

    by_column = {item["column"]: item for item in missing["byColumn"]}
    assert by_column["age"]["originalMissing"] == 2
    assert by_column["age"]["afterNormalisationMissing"] == 2
    assert by_column["age"]["normalisedMarkers"] == 2
    assert by_column["age"]["imputedCount"] == 2
    assert by_column["age"]["processedMissing"] == 0
    assert by_column["age"]["selectedStrategy"] == "mean imputation"
    assert by_column["age"]["handlingCategory"] == "imputed"
    assert by_column["sex"]["originalEmptyCells"] == 1
    assert by_column["sex"]["indicatorColumn"] == "sex_missing_indicator"

    history = comparison["transformationHistory"]["transformations"]
    imputation_history = [
        item for item in history if item["transformation"].startswith("missing_value_imputation_")
    ]
    assert len(imputation_history) == 4
    assert all(item["approvalRequired"] and item["approvalObtained"] for item in imputation_history)
    assert all(item["executionStatus"] == "completed" and item["timestamp"] for item in imputation_history)
    assert any(item["transformation"] == "missing_indicator_added" for item in history)
    assert any(item["transformation"] == "missing_marker_normalization" for item in history)
    assert comparison["preservationVerification"]["verificationResult"] == "passed"

    processed = client.get(
        f"/api/v1/datasets/{comparison['datasetId']}/versions", headers=headers
    )
    assert processed.status_code == 200, processed.text
    csv_response = client.get(
        f"/api/v1/etl/jobs/{job_id}/reports/comparison?format=csv", headers=headers
    )
    assert "Missing values,imputed with approval,,10," in csv_response.text
    pdf_response = client.get(
        f"/api/v1/etl/jobs/{job_id}/reports/comparison?format=pdf", headers=headers
    )
    assert pdf_response.status_code == 200 and pdf_response.content.startswith(b"%PDF")


def test_deletion_requires_explicit_selection_and_reports_affected_counts(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "missing-delete@example.org")
    job_id = _prepare(client, headers)
    raw_checksum = hashlib.sha256(_raw_path(client, db_session, job_id).read_bytes()).hexdigest()

    rows_preview = client.post(
        f"/api/v1/etl/jobs/{job_id}/missing-values/preview",
        headers=headers,
        json={"strategy": "remove_rows"},
    )
    assert rows_preview.status_code == 200, rows_preview.text
    assert rows_preview.json()["summary"]["deletedRows"] == 4
    assert rows_preview.json()["summary"]["deletedMissing"] == 10
    assert rows_preview.json()["canApply"] is False

    cols_preview = client.post(
        f"/api/v1/etl/jobs/{job_id}/missing-values/preview",
        headers=headers,
        json={"strategy": "remove_columns", "removeColumns": ["notes"]},
    )
    assert cols_preview.status_code == 200, cols_preview.text
    assert cols_preview.json()["summary"]["deletedColumns"] == ["notes"]
    assert cols_preview.json()["summary"]["deletedMissing"] == 3

    approved = client.post(
        f"/api/v1/etl/jobs/{job_id}/missing-values/approve",
        headers=headers,
        json={"strategy": "remove_rows", "approved": True, "approvalNote": "Synthetic sensitivity check"},
    )
    assert approved.status_code == 200, approved.text
    run = client.post(
        f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"}
    )
    assert run.status_code == 200, run.text
    assert hashlib.sha256(_raw_path(client, db_session, job_id).read_bytes()).hexdigest() == raw_checksum
    comparison = client.get(f"/api/v1/etl/jobs/{job_id}/reports/comparison", headers=headers).json()
    assert comparison["datasetStructure"]["processed"]["rows"] == 1
    assert comparison["missingValues"]["deletedMissingTotal"] == 10
    assert comparison["missingValues"]["deletedRows"] == 4
    assert comparison["missingValues"]["processedTotal"] == 0
    assert comparison["missingValues"]["strategy"] == "remove_rows"
    assert comparison["preservationVerification"]["unexpectedRowChanges"] is False


def test_medical_safety_rules_block_invalid_and_unapproved_handling(
    client: TestClient, db_session: Session
) -> None:
    headers = contributor_headers(client, db_session, "missing-safety@example.org")
    job_id = _prepare(client, headers)
    base = f"/api/v1/etl/jobs/{job_id}/missing-values"

    # Identifier imputation and removal are never permitted.
    id_impute = client.post(
        f"{base}/approve",
        headers=headers,
        json={
            "strategy": "impute",
            "columnImputations": {"participant_id": {"method": "mode"}},
            "approved": True,
        },
    )
    assert id_impute.status_code == 422
    assert "participant_id" in id_impute.text

    id_remove = client.post(
        f"{base}/approve",
        headers=headers,
        json={"strategy": "remove_columns", "removeColumns": ["participant_id"], "approved": True},
    )
    assert id_remove.status_code == 422
    assert "Identifier" in id_remove.text

    # Mean on categorical is forbidden; mode on numeric needs explicit selection.
    mean_categorical = client.post(
        f"{base}/approve",
        headers=headers,
        json={"strategy": "impute", "columnImputations": {"sex": {"method": "mean"}}, "approved": True},
    )
    assert mean_categorical.status_code == 422
    mode_numeric = client.post(
        f"{base}/approve",
        headers=headers,
        json={"strategy": "impute", "numericImputation": "mode", "approved": True},
    )
    assert mode_numeric.status_code == 422
    assert "numeric imputation methods" in mode_numeric.text

    # Constant requires type-validated values; no invented clinical values.
    bad_constant = client.post(
        f"{base}/approve",
        headers=headers,
        json={
            "strategy": "impute",
            "columnImputations": {"age": {"method": "constant", "value": "unknown"}},
            "approved": True,
        },
    )
    assert bad_constant.status_code == 422
    assert "not numeric" in bad_constant.text

    good_constant = client.post(
        f"{base}/approve",
        headers=headers,
        json={
            "strategy": "impute",
            "columnImputations": {"age": {"method": "constant", "value": "99"}},
            "approved": True,
        },
    )
    assert good_constant.status_code == 200, good_constant.text
    run = client.post(
        f"/api/v1/etl/jobs/{job_id}/run", headers=headers, json={"task": "Synthetic classification"}
    )
    assert run.status_code == 200, run.text
    comparison = client.get(f"/api/v1/etl/jobs/{job_id}/reports/comparison", headers=headers).json()
    log = {item["column"]: item for item in comparison["missingValues"]["imputationLog"]}
    assert log["age"]["method"] == "constant"
    assert log["age"]["value"] == 99
    assert log["sex"]["imputedCount"] == 0
    assert log["sex"]["method"] is None
    assert comparison["preservationVerification"]["unexpectedColumnChanges"] is False

    global_constant = client.post(
        f"{base}/preview",
        headers=headers,
        json={
            "strategy": "impute",
            "numericImputation": "constant",
            "numericConstant": "42",
            "categoricalImputation": "constant",
            "categoricalConstant": "unknown",
        },
    )
    assert global_constant.status_code == 200, global_constant.text
    assert all("approval" in issue.lower() for issue in global_constant.json()["blockingIssues"])
    values = {item["column"]: item["value"] for item in global_constant.json()["imputations"]}
    assert values["age"] == 42
    assert values["sex"] == "unknown"


def test_empty_dataset_and_zero_denominators_are_safe() -> None:
    frame = pd.DataFrame({"participant_id": pd.Series(dtype=str), "age": pd.Series(dtype=str)})
    config = MissingValueConfig()
    analysis = analyse_missing_values(frame, config)
    assert analysis["totalRecords"] == 0
    assert analysis["emptyDataset"] is True
    assert analysis["missingPercentage"] == 0.0
    assert all(item["missingPercentage"] == 0.0 for item in analysis["columns"])
    result = apply_missing_values(frame, config)
    assert result.before["totalMissingValues"] == 0
    assert result.after["totalMissingValues"] == 0
    preview = preview_missing_values(frame, config)
    assert preview["canApply"] is True
    assert preview["summary"]["remainingMissing"] == 0
